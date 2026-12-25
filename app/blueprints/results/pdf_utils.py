from contextlib import contextmanager
from io import BytesIO
import os
import re
import secrets
import threading

from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions
from flask import send_file
from email.mime.application import MIMEApplication


def _safe(text):
    """Text for the log with the query string of every address in it hidden: errors quote the address, which can carry an identifier."""
    return re.sub(r'(https?://[^\s\'"?]+)\?[^\s\'"]*', r'\1?[redacted]', str(text))


def restrict_pdf_editing(pdf_data):
    """Allow password-free reading, text extraction and printing, but no edits.

    These are standard reader-enforced permissions, not tamper protection.
    A random owner password prevents unlocking with a shared/default password.
    """
    writer = PdfWriter(clone_from=PdfReader(BytesIO(pdf_data)))
    writer.encrypt(
        user_password='', owner_password=secrets.token_urlsafe(32),
        algorithm='AES-256',
        permissions_flag=UserAccessPermissions.from_dict({
            'print': True, 'extract': True,
            'extract_text_and_graphics': True, 'print_to_representation': True,
        }),
    )
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


# Each worker runs one Chromium at a time and the other PDF requests wait for their turn. Chromium loads the result page from this same
# server, so PDF requests take at most half of a worker's threads: about as many as finish within the wait. gunicorn.conf.py sets the variable.
_pdf_requests = threading.BoundedSemaphore(max(1, int(os.environ.get('GUNICORN_THREADS') or 8) // 2))
_chromium = threading.Lock()
RENDER_WAIT_SECONDS = 15  # Nginx gives up on the whole request after 30


@contextmanager
def _render_turn():
    if not _pdf_requests.acquire(blocking=False):
        raise RuntimeError('Too many PDFs are being generated')
    try:
        if not _chromium.acquire(timeout=RENDER_WAIT_SECONDS):
            raise RuntimeError('The PDFs being generated took too long')
        try:
            yield
        finally:
            _chromium.release()
    finally:
        _pdf_requests.release()


@_render_turn()
def run_playwright_in_process(url):
    """
    Run Playwright in a separate process to avoid threading issues.
    This gives us 100% print preview accuracy as requested.
    """
    import subprocess
    import tempfile
    
    print(f"[PLAYWRIGHT] Starting PDF generation for URL: {_safe(url)}")

    # Chromium's own sandbox stays on. Only a development container that runs as root can turn it off
    # (BMH_CHROMIUM_SANDBOX=false in docker-compose.yml): Chromium refuses to sandbox as root.
    sandbox = os.environ.get("BMH_CHROMIUM_SANDBOX", "true").lower() != "false"
    
    # Create a temporary file for the PDF
    with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as temp_pdf:
        temp_pdf_path = temp_pdf.name
    
    try:
        # Create a Python script that runs Playwright
        playwright_script = f'''
import asyncio
import sys
sys.path.append("/app")

async def generate_pdf():
    try:
        from playwright.async_api import async_playwright
        print("[PLAYWRIGHT] Starting PDF generation...")
        
        async with async_playwright() as p:
            # Launch Chromium with its sandbox: Playwright turns it off unless chromium_sandbox=True.
            browser = await p.chromium.launch(
                headless=True,
                chromium_sandbox={sandbox!r},
                args=[
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-software-rasterizer",
                    "--disable-extensions",
                    "--disable-background-timer-throttling",
                    "--disable-background-networking",
                    "--disable-default-apps",
                    "--disable-sync",
                    "--mute-audio",
                    "--no-first-run",
                    "--disable-infobars"
                ]
            )
            
            print("[PLAYWRIGHT] Browser launched successfully")
            
            # Create a new page
            page = await browser.new_page()
            
            print("[PLAYWRIGHT] Navigating to: {url}")
            await page.goto("{url}", wait_until="networkidle", timeout=30000)
            
            print("[PLAYWRIGHT] Page loaded, waiting for JS/charts to render...")
            await asyncio.sleep(2)
            
            # Chromium now renders CSS margin-box footers as well. Keep the
            # original PDF footer below; suppress only the CSS duplicate here.
            # Browser printing still uses the footers from print.css.
            await page.add_style_tag(content="""
                @media print {{ @page {{
                    @bottom-left {{ content: none !important; }}
                    @bottom-right {{ content: none !important; }}
                }} }}
            """)

            # Generate PDF with margins to allow footer space
            # Bottom margin of 20mm provides space for footer text
            pdf_options = {{
                "format": "A4",
                "print_background": True,
                "margin": {{
                    "top": "0mm",
                    "right": "0mm",
                    "bottom": "20mm",  # Space for footer
                    "left": "0mm"
                }},
                "display_header_footer": True,
                "header_template": "<div></div>",  # Empty header - only footer will show
                "footer_template": """
                    <div style="font-size: 10px; color: #666; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; width: 100%; display: flex; justify-content: space-between; padding: 0 15mm;">
                        <span>Confidencial - Uso Profissional</span>
                        <span>Página <span class="pageNumber"></span> de <span class="totalPages"></span></span>
                    </div>
                """
            }}
            
            print("[PLAYWRIGHT] Generating PDF...")
            pdf_data = await page.pdf(**pdf_options)
            
            print(f"[PLAYWRIGHT] PDF generated in memory ({{len(pdf_data)}} bytes)")
            
            # Write PDF to file
            with open("{temp_pdf_path}", "wb") as f:
                f.write(pdf_data)
            print(f"[PLAYWRIGHT] PDF saved to: {temp_pdf_path}")
            
            await browser.close()
            print("[PLAYWRIGHT] Browser closed")
            
            print("[PLAYWRIGHT] SUCCESS")
            
    except Exception as e:
        error_msg = str(e)
        print(f"[PLAYWRIGHT] ERROR: {{error_msg}}")
        import traceback
        print(f"[PLAYWRIGHT] Traceback: {{traceback.format_exc()}}")
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(generate_pdf())
'''
        
        # Write the script to a temporary file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False) as script_file:
            script_file.write(playwright_script)
            script_path = script_file.name
        
        try:
            # Run the Python script
            print("[PLAYWRIGHT] Running Playwright script...")
            result = subprocess.run(
                ['python3', script_path],
                capture_output=True,
                text=True,
                timeout=150  # 150 second timeout (increased for complex pages)
            )
            
            if result.returncode != 0:
                print(f"[PLAYWRIGHT] Script failed with return code: {result.returncode}")
                print(f"[PLAYWRIGHT] ========== FULL STDOUT ==========")
                print(_safe(result.stdout) if result.stdout else "(empty)")
                print(f"[PLAYWRIGHT] ========== FULL STDERR ==========")
                print(_safe(result.stderr) if result.stderr else "(empty)")
                print(f"[PLAYWRIGHT] ================================")
                
                # Combine both outputs for better error reporting
                combined_output = []
                if result.stdout:
                    combined_output.append(f"STDOUT:\n{result.stdout}")
                if result.stderr:
                    combined_output.append(f"STDERR:\n{result.stderr}")
                if not combined_output:
                    combined_output.append("No output captured from subprocess")
                
                error_output = "\n\n".join(combined_output)
                # Truncate if too long, but keep important parts
                if len(error_output) > 5000:
                    error_output = error_output[:5000] + "\n... (truncated, see full logs above)"
                
                raise Exception(f"Playwright script failed (return code {result.returncode}):\n{error_output}")
            
            print(f"[PLAYWRIGHT] Script output: {_safe(result.stdout)}")
            
            # Read the generated PDF
            if os.path.exists(temp_pdf_path):
                with open(temp_pdf_path, 'rb') as pdf_file:
                    pdf_data = pdf_file.read()
                print(f"[PLAYWRIGHT] PDF read successfully ({len(pdf_data)} bytes)")
                return restrict_pdf_editing(pdf_data)
            else:
                raise Exception("PDF file was not created")
                
        finally:
            # Clean up script file
            if os.path.exists(script_path):
                os.unlink(script_path)
                
    finally:
        # Clean up PDF file
        if os.path.exists(temp_pdf_path):
            os.unlink(temp_pdf_path)


def pdf_download_response(pdf_data, short_id, patient_name, form_display_name):
    """The download of a result's PDF, generated now or cached: a health report that no browser or shared cache may keep."""
    # send_file encodes the file name (filename*=UTF-8'' for names outside ASCII): a header written by hand fails for them.
    response = send_file(BytesIO(pdf_data), mimetype='application/pdf', as_attachment=True,
                         download_name=f'BMH_{form_display_name}_{patient_name}_{short_id}.pdf')
    response.headers['Cache-Control'] = 'private, no-store'
    response.direct_passthrough = False  # the caller reads the body to cache it
    return response


def generate_pdf_response_from_url(short_id, patient_name, form_display_name):
    """
    Generate PDF by loading URL using Playwright (exactly like browser print preview).
    This replaces the old pyppeteer approach with modern Playwright.
    
    Args:
        short_id: The short ID of the result
        patient_name: Patient name for filename
        form_display_name: Form display name for filename
    """
    print(f"[PDF] Generating PDF from URL for result: {short_id}")
    print(f"[PDF] Form: {form_display_name}")
    
    try:
        # Generate URL to result page with print mode enabled
        # In Docker, Flask runs on localhost:5000
        # Note: results blueprint is registered with /resultados prefix
        result_url = f"http://localhost:5000/resultados/{short_id}?print_mode=1"
        print(f"[PDF] Loading URL: {_safe(result_url)}")
        
        # Run Playwright in a separate process - gives 100% print preview accuracy
        # This avoids threading issues while keeping superior rendering
        pdf_data = run_playwright_in_process(result_url)
        
        print(f"[PDF] PDF generated successfully ({len(pdf_data)} bytes)")
        
        return pdf_download_response(pdf_data, short_id, patient_name, form_display_name)
        
    except ImportError as e:
        print(f"[PDF] ERROR: playwright not available: {_safe(e)}")
        raise Exception("PDF generation failed: playwright not installed")
    except Exception as e:
        error_msg = str(e)
        print(f"[PDF] ERROR: {_safe(error_msg)}")
        import traceback
        full_traceback = traceback.format_exc()
        print(f"[PDF] Full Traceback:\n{_safe(full_traceback)}")
        # If error message is long, also log it separately
        if len(error_msg) > 1000:
            print(f"[PDF] Full Error Message (first 2000 chars):\n{_safe(error_msg[:2000])}")
        raise


def generate_pdf_attachment_from_url(short_id, patient_name, form_display_name):
    """
    Generate PDF attachment for email using Playwright.
    This replaces the old pyppeteer approach with modern Playwright.
    """
    print(f"[PDF ATTACHMENT] Generating PDF from URL for result: {short_id}")
    
    try:
        # Generate URL to result page with print mode enabled
        # Note: results blueprint is registered with /resultados prefix
        result_url = f"http://localhost:5000/resultados/{short_id}?print_mode=1"
        print(f"[PDF ATTACHMENT] Loading URL: {_safe(result_url)}")
        
        # Run Playwright in a separate process - gives 100% print preview accuracy
        # This avoids threading issues while keeping superior rendering
        pdf_data = run_playwright_in_process(result_url)
        
        print(f"[PDF ATTACHMENT] PDF generated successfully ({len(pdf_data)} bytes)")
        
        # Create email attachment
        pdf_attachment = MIMEApplication(pdf_data, _subtype="pdf")
        pdf_attachment.add_header('Content-Disposition', 'attachment', 
                                 filename=f"BMH_{form_display_name}_{patient_name}_{short_id}.pdf")
        
        return pdf_attachment
        
    except Exception as e:
        print(f"[PDF ATTACHMENT] Error: {_safe(e)}")
        import traceback
        print(f"[PDF ATTACHMENT] Traceback: {_safe(traceback.format_exc())}")
        return None

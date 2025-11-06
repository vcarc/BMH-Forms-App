import asyncio
import threading
from flask import make_response
from email.mime.application import MIMEApplication


def run_puppeteer_in_process(url):
    """
    Run Puppeteer in a separate process to avoid threading issues.
    This gives us 100% print preview accuracy as requested.
    """
    import subprocess
    import tempfile
    import os
    
    print(f"[PUPPETEER] Starting PDF generation for URL: {url}")
    
    # Create a temporary file for the PDF
    with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as temp_pdf:
        temp_pdf_path = temp_pdf.name
    
    try:
        # Create a temporary directory for Chrome user data (writable by appuser)
        user_data_dir = tempfile.mkdtemp(prefix='pyppeteer_', dir='/tmp')
        
        # Create a Python script that runs Puppeteer
        puppeteer_script = f'''
import asyncio
import sys
import tempfile
import shutil
sys.path.append("/app")

async def generate_pdf():
    try:
        from pyppeteer import launch
        print("[PUPPETEER] Starting PDF generation...")
        
        # Use a writable directory for Chrome user data
        user_data_dir = "{user_data_dir}"
        
        browser = await launch(
            headless=True,
            executablePath="/usr/bin/chromium",
            userDataDir=user_data_dir,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox", 
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--disable-extensions"
            ]
        )
        
        print("[PUPPETEER] Browser launched successfully")
        
        page = await browser.newPage()
        
        print("[PUPPETEER] Navigating to: {url}")
        await page.goto("{url}", waitUntil="networkidle0", timeout=30000)
        
        print("[PUPPETEER] Page loaded, waiting for JS/charts to render...")
        await asyncio.sleep(2)
        
        pdf_options = {{
            "format": "A4",
            "printBackground": True,
            "margin": {{
                "top": "0mm",
                "right": "0mm", 
                "bottom": "0mm",
                "left": "0mm"
            }},
            "preferCSSPageSize": False
        }}
        
        print("[PUPPETEER] Generating PDF...")
        pdf_data = await page.pdf(pdf_options)
        
        print(f"[PUPPETEER] PDF generated in memory ({{len(pdf_data)}} bytes)")
        
        # Write PDF to file
        with open("{temp_pdf_path}", "wb") as f:
            f.write(pdf_data)
        print(f"[PUPPETEER] PDF saved to: {temp_pdf_path}")
        
        await browser.close()
        print("[PUPPETEER] Browser closed")
        
        # Clean up user data directory
        try:
            shutil.rmtree(user_data_dir, ignore_errors=True)
            print("[PUPPETEER] User data directory cleaned up")
        except Exception as cleanup_error:
            print(f"[PUPPETEER] Warning: Could not clean up user data dir: {{cleanup_error}}")
        
        print("[PUPPETEER] SUCCESS")
        
    except Exception as e:
        print(f"[PUPPETEER] ERROR: {{str(e)}}")
        import traceback
        print(f"[PUPPETEER] Traceback: {{traceback.format_exc()}}")
        # Try to clean up user data directory even on error
        try:
            shutil.rmtree("{user_data_dir}", ignore_errors=True)
        except:
            pass
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(generate_pdf())
'''
        
        # Write the script to a temporary file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False) as script_file:
            script_file.write(puppeteer_script)
            script_path = script_file.name
        
        try:
            # Run the Python script
            print("[PUPPETEER] Running Puppeteer script...")
            result = subprocess.run(
                ['python3', script_path],
                capture_output=True,
                text=True,
                timeout=60  # 60 second timeout
            )
            
            if result.returncode != 0:
                print(f"[PUPPETEER] Script failed with return code: {result.returncode}")
                print(f"[PUPPETEER] STDOUT: {result.stdout}")
                print(f"[PUPPETEER] STDERR: {result.stderr}")
                raise Exception(f"Puppeteer script failed: {result.stderr}")
            
            print(f"[PUPPETEER] Script output: {result.stdout}")
            
            # Read the generated PDF
            if os.path.exists(temp_pdf_path):
                with open(temp_pdf_path, 'rb') as pdf_file:
                    pdf_data = pdf_file.read()
                print(f"[PUPPETEER] PDF read successfully ({len(pdf_data)} bytes)")
                return pdf_data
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
        # Clean up user data directory if it still exists
        if os.path.exists(user_data_dir):
            import shutil
            shutil.rmtree(user_data_dir, ignore_errors=True)


def generate_pdf_response_from_url(short_id, patient_name, form_display_name):
    """
    Generate PDF by loading URL using Puppeteer (exactly like browser print preview).
    This replaces the old pdfkit/wkhtmltopdf approach.
    """
    print(f"[PDF] Generating PDF from URL for result: {short_id}")
    print(f"[PDF] Patient: {patient_name}, Form: {form_display_name}")
    
    try:
        # Generate URL to result page with print mode enabled
        # In Docker, Flask runs on localhost:5000
        # Note: results blueprint is registered with /resultados prefix
        result_url = f"http://localhost:5000/resultados/{short_id}?print_mode=1"
        print(f"[PDF] Loading URL: {result_url}")
        
        # Run Puppeteer in a separate process - gives 100% print preview accuracy
        # This avoids threading issues while keeping the superior Puppeteer rendering
        pdf_data = run_puppeteer_in_process(result_url)
        
        print(f"[PDF] PDF generated successfully ({len(pdf_data)} bytes)")
        
        # Return as download
        response = make_response(pdf_data)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'attachment; filename="BMH_{form_display_name}_{patient_name}_{short_id}.pdf"'
        
        return response
        
    except ImportError as e:
        print(f"[PDF] ERROR: pyppeteer not available: {str(e)}")
        raise Exception("PDF generation failed: pyppeteer not installed")
    except Exception as e:
        print(f"[PDF] ERROR: {str(e)}")
        import traceback
        print(f"[PDF] Traceback: {traceback.format_exc()}")
        raise


def generate_pdf_attachment_from_url(short_id, patient_name, form_display_name):
    """
    Generate PDF attachment for email using Puppeteer.
    This replaces the old pdfkit/wkhtmltopdf approach.
    """
    print(f"[PDF ATTACHMENT] Generating PDF from URL for result: {short_id}")
    
    try:
        # Generate URL to result page with print mode enabled
        # Note: results blueprint is registered with /resultados prefix
        result_url = f"http://localhost:5000/resultados/{short_id}?print_mode=1"
        print(f"[PDF ATTACHMENT] Loading URL: {result_url}")
        
        # Run Puppeteer in a separate process - gives 100% print preview accuracy
        # This avoids threading issues while keeping the superior Puppeteer rendering
        pdf_data = run_puppeteer_in_process(result_url)
        
        print(f"[PDF ATTACHMENT] PDF generated successfully ({len(pdf_data)} bytes)")
        
        # Create email attachment
        pdf_attachment = MIMEApplication(pdf_data, _subtype="pdf")
        pdf_attachment.add_header('Content-Disposition', 'attachment', 
                                 filename=f"BMH_{form_display_name}_{patient_name}_{short_id}.pdf")
        
        return pdf_attachment
        
    except Exception as e:
        print(f"[PDF ATTACHMENT] Error: {str(e)}")
        import traceback
        print(f"[PDF ATTACHMENT] Traceback: {traceback.format_exc()}")
        return None
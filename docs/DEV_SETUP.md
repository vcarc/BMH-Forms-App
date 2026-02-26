# 🛠️ Development Environment Setup

## 📋 Prerequisites (Install These First)

### 1. Install Git
**Windows:**
- Download from: https://git-scm.com/download/win
- Run installer with default settings
- Open Command Prompt or PowerShell

**Mac:**
- Download from: https://git-scm.com/download/mac
- Or install via Homebrew: `brew install git`

**Linux (Ubuntu/Debian):**
```bash
sudo apt update
sudo apt install git
```

### 2. Install Docker Desktop
**Windows:**
- Download from: https://www.docker.com/products/docker-desktop/
- Run installer
- Restart computer when prompted
- Open Docker Desktop app

**Mac:**
- Download from: https://www.docker.com/products/docker-desktop/
- Drag Docker.app to Applications folder
- Open Docker Desktop app

**Linux (Ubuntu/Debian):**
```bash
# Install Docker
sudo apt update
sudo apt install docker.io docker-compose
sudo systemctl start docker
sudo systemctl enable docker
sudo usermod -aG docker $USER
# Log out and back in
```

### 3. Verify Installation
Open terminal/command prompt and run:
```bash
git --version
docker --version
docker-compose --version
```
All should show version numbers.

## 🚀 Quick Start

### 1. Clone and Setup

#### For Public Repositories:
```bash
# Clone the repository
git clone <your-repo-url>
cd BMH-Forms-App
```

#### For Private Repositories:

**Option A: SSH (Recommended)**
```bash
# 1. Generate SSH key (if you don't have one)
ssh-keygen -t ed25519 -C "your-email@example.com"
# Press Enter for default file location
# Press Enter twice for no passphrase (or set one)

# 2. Add SSH key to GitHub
# - Copy the public key: cat ~/.ssh/id_ed25519.pub
# - Go to GitHub → Settings → SSH and GPG keys → New SSH key
# - Paste the key and save

# 3. Clone with SSH
git clone git@github.com:your-org/BMH-Forms-App.git
cd BMH-Forms-App
```

**Option B: Personal Access Token**
```bash
# 1. Create Personal Access Token
# - Go to GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic)
# - Generate new token → Select "repo" scope
# - Copy the token (you won't see it again!)

# 2. Clone with token
git clone https://github.com/your-org/BMH-Forms-App.git
# Username: your-github-username
# Password: your-personal-access-token
cd BMH-Forms-App
```

#### Setup Environment File:
```bash
# Create .env file from template
cat > .env << 'EOF'
# BMH Forms App - Development Environment
SECRET_KEY=dev-secret-key-change-in-production
FLASK_DEBUG=1
FLASK_APP=app:create_app

# Database
DB_ROOT_PASSWORD=root_password_dev
DB_USER=bmh_user
DB_PASSWORD=dev_password_123
SQLALCHEMY_DATABASE_URI=mysql+pymysql://bmh_user:dev_password_123@db:3306/bmh_db

# Redis
REDIS_URL=redis://redis:6379/0

# AWS Configuration (optional for email testing)
AWS_ACCESS_KEY=your-aws-access-key
AWS_SECRET_KEY=your-aws-secret-key
AWS_REGION=sa-east-1

# Email (AWS SES - optional)
MAIL_SERVER=email-smtp.sa-east-1.amazonaws.com
MAIL_PORT=587
MAIL_USE_TLS=True
MAIL_USERNAME=your-ses-smtp-username
MAIL_PASSWORD=your-ses-smtp-password
MAIL_DEFAULT_SENDER=dev@yourdomain.com

# reCAPTCHA v3 (test keys - always pass validation)
RECAPTCHA_SITE_KEY=6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI
RECAPTCHA_SECRET_KEY=6LeIxAcTAAAAAGG-vFI1TnRWxMZNFuojJ4WifJWe
RECAPTCHA_MINIMUM_SCORE=0.5

# Scheduler
SCHEDULER_API_ENABLED=true
SCHEDULER_TIMEZONE=UTC
EOF

# Edit .env with your local values if needed
# Windows: notepad .env
# Mac/Linux: nano .env
```

#### Team Access Setup:
**If you're the repository owner:**
- Go to your repository → Settings → Manage access
- Click "Invite a collaborator"
- Enter their GitHub username or email
- They'll receive an invitation email

**If you're a team member:**
- Wait for the invitation email
- Click "Accept invitation"
- You can then clone the repository

### 2. Configure Your `.env` File

The `.env` file has been created with sensible defaults. Here's what you need to change:

#### Required Changes:

```bash
# Generate a secure secret key
SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')

# Database credentials (can keep defaults for local dev)
DB_ROOT_PASSWORD=root_password_dev
DB_USER=bmh_user
DB_PASSWORD=dev_password_123
```

#### Optional (for testing email/AWS features):

```bash
# AWS SES (same as production for environment parity)
# Use SES sandbox mode for development - only sends to verified addresses
AWS_ACCESS_KEY=your-aws-key
AWS_SECRET_KEY=your-aws-secret
MAIL_USERNAME=your-ses-smtp-username
MAIL_PASSWORD=your-ses-smtp-password
MAIL_DEFAULT_SENDER=dev@yourdomain.com  # Must be verified in SES

# Or leave email fields empty to skip email functionality
MAIL_USERNAME=
MAIL_PASSWORD=
```

#### reCAPTCHA (Test Keys Provided):

The `.env` file includes Google's test keys that **always pass validation**. These are perfect for local development:

```bash
# These test keys are PUBLIC and safe to use in development
RECAPTCHA_SITE_KEY=6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI
RECAPTCHA_SECRET_KEY=6LeIxAcTAAAAAGG-vFI1TnRWxMZNFuojJ4WifJWe
```

### 3. Start Development Environment

**First, make sure Docker Desktop is running:**
- Windows/Mac: Look for Docker whale icon in system tray
- Linux: Docker should be running automatically

**Then start the application:**
```bash
# Start all services with Docker Compose
docker-compose up -d

# Check if services are running
docker-compose ps

# View logs (optional)
docker-compose logs -f web
```

**What this does:**
- Downloads and starts MySQL database
- Downloads and starts Redis cache
- Downloads and starts the web application
- Downloads and starts nginx web server

### 4. Initialize Database

```bash
# Enter the web container (this opens a shell inside the container)
docker-compose exec web bash

# Run database migrations (creates tables)
flask db upgrade

# (Optional) Create test data
python create_test_data.py

# Exit container (type 'exit' or press Ctrl+D)
exit
```

### 5. Access the Application

**Open your web browser and go to:**
- **Main Application**: http://localhost:5000
- **phpMyAdmin** (database management): http://localhost:8080

**Other services (for advanced users):**
- **MySQL Database**: localhost:3306
- **Redis Cache**: localhost:6379

---

## 📁 Environment File Structure

```
.env              ← Your local config (gitignored, NEVER commit!)
.env.prod         ← Should NOT exist! (Production uses Parameter Store)
```

---

## 🔒 Security Best Practices for Dev

### ✅ DO:
- Keep `.env` in `.gitignore` (already configured)
- Use AWS SES sandbox mode for email testing (environment parity)
- Use Google's test reCAPTCHA keys (provided in `.env` template)
- Generate unique `SECRET_KEY` for each developer
- Leave email fields empty if you don't need to test email functionality

### ❌ DON'T:
- Commit `.env` to git
- Use production credentials locally
- Share your `.env` file via Slack/email
- Use production database from local machine
- Hardcode secrets in code

---

## 🐛 Troubleshooting

### Docker Not Starting:

**Windows:**
- Make sure Docker Desktop is running (whale icon in system tray)
- If Docker Desktop won't start, try restarting your computer
- Check if Hyper-V is enabled in Windows Features

**Mac:**
- Make sure Docker Desktop is running (whale icon in menu bar)
- If Docker Desktop won't start, try restarting your computer

**Linux:**
```bash
# Check if Docker is running
sudo systemctl status docker

# Start Docker if not running
sudo systemctl start docker
```

### Database Connection Issues:

```bash
# Check if MySQL is running
docker-compose ps db

# Check MySQL logs
docker-compose logs db

# Restart all services
docker-compose restart
```

### Git Clone Issues:

**"Repository not found" error:**
- Make sure you have access to the private repository
- Check if you're using the correct repository URL
- Verify you're logged into GitHub

**"Authentication failed" error:**
- For SSH: Make sure your SSH key is added to GitHub
- For HTTPS: Make sure you're using a Personal Access Token (not your password)

**"Permission denied" error:**
- Ask the repository owner to invite you as a collaborator
- Or ask them to add you to the GitHub organization

### Port Already in Use:

If you get "port already in use" errors:
```bash
# Stop all services
docker-compose down

# Check what's using the ports
# Windows: netstat -ano | findstr :5000
# Mac/Linux: lsof -i :5000

# Kill the process using the port, then restart
docker-compose up -d
```

### Redis Connection Issues:

```bash
# Check if Redis is running
docker-compose ps redis

# Test Redis connection
docker-compose exec redis redis-cli ping
# Should return: PONG
```

### Email Not Sending:

For local development, you have two options:

**Option 1: Use AWS SES (Recommended for environment parity)**
1. Set up AWS SES in sandbox mode (only sends to verified addresses)
2. Verify your sender email in AWS SES console
3. Use your SES SMTP credentials in `.env`

**Option 2: Skip Email in Development**
1. Leave email fields empty in `.env`:
```bash
MAIL_USERNAME=
MAIL_PASSWORD=
```
2. The application will handle missing email credentials gracefully

---

## 🧪 Running Tests

```bash
# Run all tests
docker-compose exec web python tests/run_all_tests.py

# Run specific test categories
docker-compose exec web python tests/run_unit_tests.py
docker-compose exec web python tests/run_integration_tests.py
docker-compose exec web python tests/run_e2e_tests.py
docker-compose exec web python tests/run_redis_tests.py

# Run specific test file
docker-compose exec web pytest tests/unit/test_auth_utils.py

# Run with coverage
docker-compose exec web pytest --cov=app tests/
```

---

## 🔄 Common Commands

**Basic Commands:**
```bash
# Start all services
docker-compose up -d

# Stop all services
docker-compose down

# Restart all services
docker-compose restart

# View logs
docker-compose logs -f
```

**Development Commands:**
```bash
# Rebuild after code changes
docker-compose up -d --build

# Stop and remove volumes (fresh start - deletes all data!)
docker-compose down -v

# Access web container shell
docker-compose exec web bash

# Access MySQL shell
docker-compose exec db mysql -u bmh_user -p bmh_db
```

**What each command does:**
- `up -d`: Start services in background
- `down`: Stop and remove containers
- `restart`: Restart all services
- `logs -f`: Show live logs
- `exec web bash`: Open shell inside web container

---

## 📦 Installing New Dependencies

```bash
# Add package to requirements.txt
echo "new-package==1.0.0" >> requirements.txt

# Rebuild container
docker-compose up -d --build web
```

---

## 🎯 Development Tips

### Hot Reloading:
The development server automatically reloads when you change Python files. No need to restart!

### Debugging:
Use `print()` statements or set up a debugger. Logs appear in `docker-compose logs -f web`

### Database Changes:
```bash
# Create migration after model changes
docker-compose exec web flask db migrate -m "description of changes"

# Apply migration
docker-compose exec web flask db upgrade

# Rollback migration
docker-compose exec web flask db downgrade
```

---

## 🆘 Need Help?

- Check the main `README.md` for more information
- Review logs: `docker-compose logs -f`
- Restart services: `docker-compose restart`
- Fresh start: `docker-compose down -v && docker-compose up -d --build`

---

## 📧 Email Configuration Notes

### AWS SES Sandbox Mode
- **Development**: SES sandbox only sends to verified email addresses
- **Production**: SES production mode sends to any address
- **Cost**: First 62,000 emails/month are FREE
- **Setup**: Verify sender email in AWS SES console

### Skip Email in Development
If you don't need to test email functionality:
```bash
# In .env - leave these empty
MAIL_USERNAME=
MAIL_PASSWORD=
```

---

## ⚡ Next Steps

Once your dev environment is working:

1. ✅ Development environment is ready!
2. 📖 Read the production deployment guide: `QUICK_START_PRODUCTION.md`
3. 🚀 Learn about AWS Parameter Store for production secrets


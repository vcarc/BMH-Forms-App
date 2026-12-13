# 360BMH - Enterprise Patient Assessment Platform

[![Flask](https://img.shields.io/badge/Flask-2.2.5-green.svg)](https://flask.palletsprojects.com/)
[![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-enabled-blue.svg)](https://www.docker.com/)
[![AWS](https://img.shields.io/badge/AWS-Parameter%20Store-orange.svg)](https://aws.amazon.com/systems-manager/)
[![Redis](https://img.shields.io/badge/Redis-5.0+-red.svg)](https://redis.io/)
[![LGPD](https://img.shields.io/badge/LGPD-Compliant-green.svg)](https://www.gov.br/cidadania/pt-br/acesso-a-informacao/lgpd)

360BMH is a comprehensive patient well-being tracking platform designed for professionals and their patients. The platform enables professionals to assess and monitor patients' holistic health across mental-emotional, physical, and lifestyle dimensions through specialized assessment tools, generating automated reports for evidence-based therapeutic interventions.

**Owner:** Casa dos Insights®

---

## 🎯 Overview

The platform provides a complete digital health assessment ecosystem with specialized psychometric tools, automated scoring algorithms, and professional reporting capabilities designed specifically for Body Mind Health (BMH) practitioners.

### Core Capabilities

**Clinical Assessment Tools**
- **Stages of Change Scale (URICA-32)** - Behavioral change readiness assessment with 4 stages: Precontemplation, Contemplation, Action, Maintenance
- **Health Wheel (Roda da Saúde)** - 8-dimensional well-being assessment covering mental health, physical health, nutrition, sleep, relationships, purpose, stress management, and physical activity
- **Metabolic Risk Screening** - Cardiovascular and metabolic health risk stratification
- **DASS-21** - Depression, Anxiety, and Stress Scales with clinical severity classification

**Professional Features**
- Secure, tokenized patient access links with 24-hour expiration
- Automated psychometric scoring with validated algorithms
- Professional-grade PDF reports with category breakdowns and progress tracking
- Patient management dashboard with multi-dimensional health visualization
- Email notifications via AWS SES for form completion events
- LGPD-compliant data protection with professional-scoped access control

---

## 🏗️ Architecture & Technical Design

### System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Nginx Reverse Proxy                       │
│          SSL/TLS Termination · Rate Limiting                 │
│          Security Headers · Static Asset Serving             │
└──────────────────────┬──────────────────────────────────────┘
                       │
          ┌────────────┴────────────┐
          │                         │
┌─────────▼─────────┐    ┌──────────▼────────┐
│   Flask App       │    │   Redis Cache      │
│   (Gunicorn)      │◄───┤   Session Store    │
│                   │    │   Rate Limiter     │
│  • Blueprints     │    └────────────────────┘
│  • Service Layer  │
│  • ORM Models     │    ┌────────────────────┐
│  • APScheduler    │    │   MySQL Database   │
│  • Cache Layer    │◄───┤   SQLAlchemy ORM   │
└───────────────────┘    │   Connection Pool  │
          │              └────────────────────┘
          │
┌─────────▼──────────────────────────────────┐
│        AWS Services Integration             │
│  • Parameter Store (Secrets Management)     │
│  • SES (Email Delivery)                     │
│  • IAM Roles (Least-Privilege Access)       │
└─────────────────────────────────────────────┘
```

### Service-Oriented Architecture

**Separation of Concerns**
- **Blueprint Layer** - Route handling and HTTP request/response
- **Service Layer** - Business logic and orchestration
  - `FormService` - Form workflow management
  - `FormStatusService` - Form lifecycle and expiration
  - `CacheManagementService` - Intelligent cache invalidation
  - `DashboardService` - Data aggregation and filtering
  - `EmailService` - Notification handling
  - `TimeService` - Timezone-aware datetime operations
  - `PatientDeletionService` - LGPD-compliant data deletion
  - `DataValidationService` - Input validation and sanitization
  - `ResultTemplateService` - PDF report generation
- **Data Access Layer** - SQLAlchemy ORM models with relationship management
- **Validation Layer** - Input sanitization and XSS protection
- **Session Layer** - Stateful form progression with token-based security

### Technology Stack

**Backend Framework**
- Flask 2.2.5 with application factory pattern
- SQLAlchemy ORM with connection pooling
- Flask-Migrate for database schema versioning
- Flask-Login for authentication state management
- Gunicorn WSGI server with multi-worker support

**Data Layer**
- MySQL 8.0 with UTF-8mb4 encoding
- Redis 5.0+ for caching and sessions
- Database-backed rate limiting
- APScheduler with SQLAlchemy job store

**Infrastructure**
- Docker & Docker Compose for containerization
- Nginx as reverse proxy with HTTP/2 support
- AWS Parameter Store for encrypted secrets
- AWS SES for transactional email delivery
- Let's Encrypt for SSL/TLS certificates

**Security & Compliance**
- reCAPTCHA v3 for bot protection
- Progressive rate limiting with database-backed attempt tracking
- XSS protection with input sanitization framework
- LGPD compliance with audit trails and data isolation
- CSRF protection with time-limited tokens

---

## 🔐 Security Architecture

### Multi-Layer Security Model

**Authentication & Authorization**
- Email verification with expiring tokens
- Password reset with secure token hashing (SHA-256)
- Database-backed security attempt tracking
- Professional-scoped data access with row-level isolation

**Rate Limiting & Abuse Prevention**
- Progressive delay system: 5 attempts → 1min, 10 attempts → 5min, 15+ attempts → 15min cooldown
- Database-persisted attempt tracking (survives restarts)
- Nginx-level rate limiting: 5 req/min (login), 30 req/min (API), 100 req/min (general)
- reCAPTCHA v3 with 0.5 threshold in production

**Data Protection**
- AWS Parameter Store with KMS encryption for secrets
- Environment-based configuration isolation
- No secrets in version control
- TLS 1.2/1.3 for data in transit
- Session signing with cryptographic keys
- SQL injection prevention via parameterized queries

**Infrastructure Security**
- Security headers: X-Frame-Options, X-Content-Type-Options, CSP, HSTS
- HTTP → HTTPS automatic redirect in production
- Health endpoints blocked from external access
- Docker container isolation

**LGPD Compliance**
- Professional-scoped data access (users only see their patients)
- Audit trail logging with rotation
- Secure data deletion workflows
- Right to data portability (export capabilities)

---

## ⚡ Performance & Scalability

### Intelligent Caching Strategy

**Pattern-Based Cache Invalidation**
```python
# Cache keys organized by domain
bmh_cache:dashboard:{professional_id}:*
bmh_cache:patients:{professional_id}:*
bmh_cache:forms:{form_name}:*
```

**Cache Warming**
- Automated cache pre-population after deployment
- Endpoint: `POST /admin/cache/warm` with deployment token authentication
- Performance metrics tracking via `GET /admin/cache/stats`

**Selective Invalidation**
- Patient cache invalidation on form completion
- Dashboard cache clearing on data changes
- Form-specific cache patterns for granular control

### Database Optimization

**Connection Pooling**
```python
pool_size=20, max_overflow=30, pool_timeout=20s
pool_pre_ping=True, pool_recycle=300s
```

**Query Optimization**
- Indexed columns for frequent lookups (email, CPF, tokens, short_id)
- Relationship lazy loading configuration
- Database-level prepared statements

### Background Job Processing

**APScheduler Tasks**
- **Form Expiration** - Hourly check for 24h+ old pending forms
- **Token Cleanup** - Daily removal of expired verification/reset tokens
- **Security Cleanup** - Daily purge of old security attempts (30-day retention)
- **Cancelled Form Deletion** - Daily removal of 48h+ old cancelled forms

**Job Store Persistence**
- SQLAlchemy-backed job store for restart resilience
- Event listeners for execution tracking
- Timezone-aware scheduling (America/Sao_Paulo)

---

## 📊 Comprehensive Logging System

### Structured Multi-Channel Logging

**Application Logs**
- `bmh_app.log` - General application events (10MB rotation, 10 backups)
- `bmh_errors.log` - Error-level events only (5MB rotation, 5 backups)
- `bmh_access.log` - HTTP request/response logs (daily rotation, 30-day retention)
- `bmh_security.log` - Authentication and security events (5MB rotation, 10 backups)
- `bmh_business.log` - Business logic events (form submissions, user actions) (10MB rotation, 15 backups)

**Contextual Logging**
```
[timestamp] LEVEL in module.function (file:line): message
User: email@example.com - IP: 192.168.1.1 - Action: form_completed
Response time: 0.342s - Status: 200
```

**Performance Monitoring**
- Request/response time tracking
- Database query performance logging
- Cache hit/miss statistics
- Scheduler execution history

---

## 🧪 Testing Strategy

### Test Coverage Pyramid

**Unit Tests** (25+ files)
- Model layer tests (`test_user.py`, `test_form_result.py`, `test_patient.py`, `test_tokens.py`)
- Service layer tests (`test_form_service.py`, `test_cache_management_service.py`, `test_dashboard_service.py`)
- Utility function tests (`test_auth_utils.py`, `test_forms_utils.py`, `test_email_utils.py`)
- Scoring algorithm validation (`test_form1_scoring.py`)

**Integration Tests** (35+ files)
- API endpoint testing (`test_api_endpoints.py`, `test_auth_flows.py`, `test_results.py`)
- Database interaction tests (`test_cache_invalidation.py`)
- Redis integration (`test_redis_integration.py`, `test_redis_failover.py`, `test_redis_performance.py`, `test_redis_security.py`, `test_redis_production.py`)
- Form workflow tests (`test_form_completion.py`, `test_form_replacement.py`, `test_form_status_flows.py`)
- Frontend component tests (`test_flash_display.py`, `test_form_submission_handler.py`)
- Nginx configuration tests (`test_nginx.py`)

**End-to-End Tests** (5+ files)
- Complete user workflows (`test_real_user_flows.py`)
- Multi-form scenarios (`test_multiple_form_instances.py`)
- Form completion flows (`test_complete_form_flows.py`)

**Production Environment Tests**
- Redis security and performance validation (`test_redis_security.py`, `test_redis_production.py`)
- Nginx configuration testing (`test_nginx.py`)
- SSL/TLS setup verification
- Real user flow testing (`test_real_user_flows.py`)
- Form completion scenarios (`test_form_completion.py`)

**Specialized Test Runners**
```bash
# Category-specific execution
python tests/run_unit_tests.py      # Unit tests only
python tests/run_integration_tests.py  # Integration tests
python tests/run_e2e_tests.py       # End-to-end flows
python tests/run_redis_tests.py     # Redis-specific tests
python tests/run_all_tests.py       # All tests with summary
```

---

## 🚀 Deployment Architecture

### One-Command Production Deployment

```bash
./scripts/deploy_production.sh
```

**Automated Deployment Workflow**
1. AWS CLI credential verification
2. Parameter Store setup and validation (interactive if needed)
3. Secret loading from AWS Systems Manager
4. Docker image building with layer caching
5. Database migration execution
6. Container orchestration with health checks
7. Cache warming for optimal performance
8. SSL/TLS certificate configuration
9. Nginx reverse proxy initialization
10. Zero-downtime rolling deployment

**Deployment Scripts**
- `scripts/deploy_production.sh` - Complete production deployment automation
- `scripts/setup_parameter_store.py` - Interactive AWS Parameter Store configuration
- `scripts/test_parameter_store.py` - Validate Parameter Store connectivity and permissions

### Environment Parity

**Development**
```yaml
# docker-compose.yml
- Redis for caching (dev parity)
- MySQL 8.0 database
- Flask debug mode
- Hot-reload enabled
- Local file logging
```

**Production**
```yaml
# docker-compose.prod.yml
- Gunicorn multi-worker WSGI
- Redis with password authentication
- Nginx reverse proxy with SSL
- Parameter Store secrets
- Structured logging with rotation
```

### Health Monitoring

**Health Check Endpoint** (`/health`)
```json
{
  "status": "healthy",
  "timestamp": "2025-10-21T10:30:00Z",
  "version": "1.0.0",
  "database": "connected",
  "cache": "connected"
}
```

**Monitoring Capabilities**
- Database connection validation
- Redis connectivity checks
- Application version tracking
- Timestamp for uptime monitoring

---

## 📁 Project Structure

```
BMH-Forms-App/
├── app/
│   ├── blueprints/          # Modular route handlers
│   │   ├── admin/          # Admin panel with cache management
│   │   ├── auth/           # Authentication flows
│   │   ├── dashboard/      # Professional dashboard
│   │   ├── forms/          # Dynamic form system
│   │   │   ├── form1/     # Stages of Change (URICA-32)
│   │   │   ├── form2/     # Health Wheel
│   │   │   ├── form3/     # Metabolic Screening
│   │   │   ├── form4/     # DASS-21
│   │   │   ├── routes.py  # Dynamic blueprint factory
│   │   │   ├── services.py      # Form business logic
│   │   │   ├── session_service.py  # Session management
│   │   │   ├── validation.py    # Input validation
│   │   │   └── responses.py     # Response helpers
│   │   ├── forms_management/  # Form assignment and lifecycle
│   │   ├── results/        # Result viewing and PDF generation
│   │   ├── shared_results/ # Secure result sharing with OTP
│   │   ├── home/          # User home dashboard
│   │   └── legal/         # Privacy policy and terms
│   │
│   ├── services/           # Business logic layer
│   │   ├── cache_management_service.py  # Cache invalidation
│   │   ├── dashboard_service.py         # Data aggregation
│   │   ├── form_status_service.py       # Form lifecycle
│   │   ├── time_service.py              # Timezone handling
│   │   └── patient_deletion_service.py  # LGPD compliance
│   │
│   ├── models.py           # SQLAlchemy ORM models
│   ├── extensions.py       # Flask extensions initialization
│   ├── commands.py         # Flask CLI commands
│   ├── tasks.py            # APScheduler background jobs
│   ├── logging_config.py   # Structured logging setup
│   ├── email_service.py    # AWS SES integration
│   ├── error_handlers.py   # Global error handling
│   │
│   ├── static/
│   │   ├── css/           # Tailwind CSS + custom styles
│   │   ├── js/            # Vanilla JavaScript (36 files)
│   │   └── images/        # Assets and branding
│   │
│   └── templates/          # Jinja2 templates (36 files)
│
├── tests/                  # Comprehensive test suite
│   ├── unit/              # Isolated component tests
│   ├── integration/       # Multi-component tests
│   ├── e2e/               # End-to-end workflows
│   ├── fixtures/          # Test data generators
│   ├── run_all_tests.py   # Complete test runner
│   ├── run_unit_tests.py  # Unit test runner
│   ├── run_integration_tests.py  # Integration test runner
│   ├── run_e2e_tests.py   # E2E test runner
│   └── run_redis_tests.py # Redis-specific tests
│
├── migrations/             # Database version control
│   └── versions/          # 27 migration files
│
├── scripts/               # Automation and DevOps
│   ├── deploy_production.sh      # One-command deployment
│   ├── setup_parameter_store.py  # AWS secrets setup
│   └── test_parameter_store.py   # Secret validation
│
├── nginx/                 # Reverse proxy configuration
│   ├── nginx.conf        # Production config with SSL
│   ├── nginx-dev.conf    # Development config
│   └── Dockerfile        # Nginx container
│
├── docs/                  # Comprehensive documentation
│   ├── DEV_SETUP.md                  # Development guide
│   ├── PROD_DEPLOYMENT.md            # Production deployment
│   ├── SECRETS_MANAGEMENT.md         # AWS Parameter Store
│   └── QUICK_START_PRODUCTION.md    # 5-minute setup
│
├── docker-compose.yml          # Development environment
├── docker-compose.prod.yml     # Production environment
├── Dockerfile                  # Flask app container
├── requirements.txt            # Python dependencies
├── config.py                   # Development configuration
├── config_prod.py              # Production configuration
└── README.md                   # This file
```

---

## 🛠️ Quick Start

### Development Environment

**Prerequisites**
- Docker Desktop (4GB+ RAM recommended)
- Git
- Optional: Python 3.8+ for local development

**Setup**
```bash
# Clone repository
git clone <repository-url>
cd BMH-Forms-App

# Configure environment
cp .env.example .env
# Edit .env with your development credentials

# Launch development stack
docker-compose up -d

# Initialize database
docker-compose exec web flask db upgrade

# Create admin user (optional)
docker-compose exec web flask create-admin

# Access application
open http://localhost:5000
```

**Local HTTPS**

On its first start, the development Nginx creates a self-signed certificate for `localhost`, `127.0.0.1` and `::1` in `nginx/ssl/` (git-ignored, valid 825 days). Restarts keep it. A missing, unreadable, mismatched or expired pair is replaced automatically. Staging and production never use it.

Trust it once per computer so the browser shows https://localhost as secure:

```bash
# macOS (login keychain; asks for your password)
security add-trusted-cert -r trustRoot -p ssl -k ~/Library/Keychains/login.keychain-db nginx/ssl/cert.pem

# Linux (Chrome and Chromium; needs libnss3-tools)
certutil -d sql:$HOME/.pki/nssdb -A -t "P,," -n bmh-localhost -i nginx/ssl/cert.pem

# Windows (current user)
certutil -user -addstore Root nginx\ssl\cert.pem
```

Then quit the browser completely (Cmd+Q on macOS) and reopen it: an open browser keeps an earlier "Proceed anyway" decision, which still shows "Not secure". Firefox keeps its own list: import the file under Settings › Privacy & Security › Certificates.

Verify:

```bash
openssl x509 -in nginx/ssl/cert.pem -noout -subject -enddate -ext subjectAltName
security verify-cert -c nginx/ssl/cert.pem -p ssl -s localhost   # macOS: "certificate verification successful"
```

Renew: delete `nginx/ssl/cert.pem` and `nginx/ssl/key.pem`, run `docker compose restart nginx`, remove the old certificate from the trust store and trust the new one. Nginx logs a warning when fewer than 30 days remain.

**Development Workflow**
```bash
# View logs
docker-compose logs -f web

# Run tests
docker-compose exec web python tests/run_all_tests.py
# Or run specific test categories:
docker-compose exec web python tests/run_unit_tests.py
docker-compose exec web python tests/run_integration_tests.py
docker-compose exec web python tests/run_e2e_tests.py

# Access database
docker-compose exec db mysql -u bmh_user -p bmh_db

# Access Redis CLI
docker-compose exec redis redis-cli

# Run migrations
docker-compose exec web flask db migrate -m "description"
docker-compose exec web flask db upgrade
```

### Production Deployment

**Prerequisites**
- AWS Account with configured CLI (`aws configure`)
- EC2 or Lightsail instance (2GB+ RAM, 20GB+ disk)
- Domain name (optional, for SSL)

**Deployment**
```bash
# One-command deployment
./scripts/deploy_production.sh

# The script will:
# 1. Verify AWS credentials
# 2. Set up Parameter Store (interactive)
# 3. Load secrets securely
# 4. Build and deploy containers
# 5. Run database migrations
# 6. Warm caches
# 7. Configure SSL (if domain provided)
```

**Manual Deployment**
See `docs/PROD_DEPLOYMENT.md` for step-by-step instructions.

---

## 📚 Documentation

| Document | Purpose | Audience |
|----------|---------|----------|
| **[Development Setup](docs/DEV_SETUP.md)** | Local environment configuration | Developers |
| **[Production Deployment](docs/PROD_DEPLOYMENT.md)** | AWS deployment guide | DevOps Engineers |
| **[Secrets Management](docs/SECRETS_MANAGEMENT.md)** | Parameter Store reference | DevOps/Security |
| **[Quick Start Production](docs/QUICK_START_PRODUCTION.md)** | 5-minute deployment | All Users |
| **[Services Architecture](docs/SERVICES_ARCHITECTURE.md)** | Service layer documentation | Developers/Architects |

---

## 🔧 Configuration

### Environment Variables

**Development** (`.env`)
```bash
# Flask
SECRET_KEY=dev-secret-key-change-in-production
FLASK_DEBUG=1
FLASK_APP=app:create_app

# Database
DB_ROOT_PASSWORD=root_password
DB_USER=bmh_user
DB_PASSWORD=bmh_password
SQLALCHEMY_DATABASE_URI=mysql+pymysql://bmh_user:bmh_password@db:3306/bmh_db

# Redis
REDIS_URL=redis://redis:6379/0

# AWS Configuration
AWS_ACCESS_KEY=your-aws-access-key
AWS_SECRET_KEY=your-aws-secret-key
AWS_REGION=sa-east-1

# Email (AWS SES)
MAIL_SERVER=email-smtp.sa-east-1.amazonaws.com
MAIL_PORT=587
MAIL_USE_TLS=True
MAIL_USERNAME=your-smtp-username
MAIL_PASSWORD=your-smtp-password
MAIL_DEFAULT_SENDER=noreply@yourdomain.com

# reCAPTCHA v3 (test keys for development)
RECAPTCHA_SITE_KEY=6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI
RECAPTCHA_SECRET_KEY=6LeIxAcTAAAAAGG-vFI1TnRWxMZNFuojJ4WifJWe
RECAPTCHA_MINIMUM_SCORE=0.5

# Scheduler
SCHEDULER_API_ENABLED=true
SCHEDULER_TIMEZONE=UTC
```

**Production** (AWS Parameter Store)
```bash
# All secrets stored in Parameter Store
/bmh/prod/secret-key
/bmh/prod/db-root-password
/bmh/prod/db-password
/bmh/prod/redis-password
/bmh/prod/mail-username
/bmh/prod/mail-password
/bmh/prod/recaptcha-secret-key
# ... see SECRETS_MANAGEMENT.md for complete list
```

---

## 💡 Key Features Deep Dive

### Dynamic Form System

**Modular Form Architecture**
Each form is a self-contained module with:
- `questions.py` - Question definitions and presentation logic
- `scoring.py` - Validated psychometric algorithms
- Dynamic blueprint registration at runtime

**Token-Based Access**
- Unique, secure tokens generated per patient per form
- 24-hour automatic expiration
- One-time use enforcement
- Professional ID encoding for audit trails

**Session Management**
- Stateful progression tracking
- Answer persistence with form_token isolation
- Multi-form support (patients can have multiple pending assessments)
- Resume capability for incomplete forms

### Professional Dashboard

**Data Visualization**
- Multi-patient overview with filterable table
- Form completion status tracking
- Last submission timestamps
- Direct links to patient results

**Performance Optimization**
- Cached patient data with pattern-based invalidation
- Lazy loading for large datasets
- Progressive enhancement for real-time updates

### Result Generation

**Automated Scoring**
- Validated psychometric algorithms
- Subscale calculation with clinical interpretation
- Severity classification (DASS-21: Normal/Mild/Moderate/Severe/Extremely Severe)
- Stage determination (URICA: Precontemplation/Contemplation/Action/Maintenance)

**Professional Reports**
- PDF generation with pyppeteer
- Category breakdowns with visual indicators
- Historical comparison for progress tracking
- Secure sharing with OTP-protected links

### Advanced Service Architecture

**Enhanced Service Layer**
- `PatientDeletionService` - LGPD-compliant data deletion with audit trails
- `DataValidationService` - Comprehensive input validation and XSS protection
- `ResultTemplateService` - Dynamic PDF report generation with custom templates
- `DashboardFilters` - Type-safe filtering system with date ranges and form status
- `TimeService` - Timezone-aware datetime operations for global deployment

---

## 🧩 Advanced Features

### Cache Warming

**Purpose**: Pre-populate frequently accessed caches after deployment to ensure optimal first-request performance.

**Endpoint**: `POST /admin/cache/warm`

**Authentication**: 
- Admin user session OR
- Deployment token (`X-Deployment-Token` header)

**Usage**:
```bash
# Manual warming (admin authenticated)
curl -X POST https://yourdomain.com/admin/cache/warm \
  -H "Cookie: session=your-session-cookie"

# Automated warming (deployment script)
curl -X POST http://web:5000/admin/cache/warm \
  -H "X-Deployment-Token: $DEPLOYMENT_TOKEN"
```

### Cache Statistics

**Endpoint**: `GET /admin/cache/stats`

**Response**:
```json
{
  "status": "success",
  "stats": {
    "memory_used_mb": 12.45,
    "memory_peak_mb": 15.23,
    "keys_count": 342,
    "uptime_hours": 72.5,
    "cache_prefix": "bmh_prod_cache:",
    "cache_type": "RedisCache"
  }
}
```

### CLI Commands

```bash
# User management
flask create-admin              # Create admin user
flask list-users                # List all users

# Database management
flask db upgrade                # Apply migrations
flask db migrate -m "message"   # Create migration

# Cache management
flask clear-cache               # Clear all caches

# Scheduled task testing
flask run-task expire_forms     # Manually run form expiration
flask run-task cleanup_tokens   # Clean expired tokens
```

---

## 🔍 Monitoring & Observability

### Log Analysis

**Access Pattern Analysis**
```bash
# Top IP addresses
grep -o '\[.*\]' logs/bmh_access.log | sort | uniq -c | sort -rn | head -10

# Response time statistics
grep 'Response time' logs/bmh_access.log | awk '{print $NF}' | sed 's/s$//' | \
  awk '{sum+=$1; count++} END {print "Avg:", sum/count "s"}'

# Error rate
grep 'HTTP [45]' logs/bmh_access.log | wc -l
```

**Security Monitoring**
```bash
# Failed login attempts
grep "Failed login" logs/bmh_security.log | tail -20

# Rate limit violations
grep "Rate limit exceeded" logs/bmh_security.log
```

### Performance Metrics

**Database Connection Pool**
```python
# Monitor pool status
from app.extensions import db
print(db.engine.pool.status())
```

**Cache Hit Rate**
- Available via `/admin/cache/stats` endpoint
- Monitor Redis memory usage
- Track eviction rate

---

## 💰 Cost Optimization

**AWS Free Tier Eligible**
- Parameter Store: FREE for Standard parameters (unlimited)
- SES: First 62,000 emails/month FREE (when sending from EC2)
- CloudTrail: FREE for first trail

**Total Monthly Cost** (small to medium deployments)
- EC2 t2.micro (Free Tier): $0
- Storage (20GB EBS): ~$2
- Network transfer: ~$1-5
- **Total: ~$3-7/month** (excluding domain costs)

**Production Recommendations**
- t2.small or better for production workloads ($17/month)
- Automated backups to S3 ($0.023/GB/month)
- CloudWatch monitoring ($0 for basic metrics)

---

## 🔐 LGPD Compliance

### Data Protection Measures

**Personal Data Handling**
- Professional-scoped access control (row-level security)
- Encrypted storage of health assessment data
- Secure deletion workflows with audit trails
- No cross-professional data leakage

**Audit Trails**
- All access logged with user identification
- Security events tracked with IP addresses
- Business logic events recorded
- 30-day log retention by default

**Data Subject Rights**
- Patient data export capabilities
- Secure deletion via `patient_deletion_service.py`
- Access transparency through audit logs

### Compliance Features

**Consent Management**
- Terms and privacy policy acceptance tracking
- Legal blueprint for policy display

**Data Minimization**
- Only essential patient data collected
- Time-limited token access
- Automatic expiration of unused forms

**Security Safeguards**
- Encryption in transit (TLS 1.2/1.3)
- Encrypted secrets at rest (AWS KMS)
- Access controls and authentication
- Rate limiting and abuse prevention

---

## 🐛 Troubleshooting

### Common Issues

**Database Connection Errors**
```bash
# Check database container
docker-compose ps db

# Verify connection
docker-compose exec db mysql -u root -p

# Check connection pool
docker-compose logs web | grep "pool"
```

**Redis Connection Issues**
```bash
# Check Redis container
docker-compose ps redis

# Test connection
docker-compose exec redis redis-cli ping

# Check cache configuration
docker-compose exec web python -c "from app.extensions import cache; print(cache)"
```

**Parameter Store Access Denied**
```bash
# Verify AWS credentials
aws sts get-caller-identity

# Test parameter access
python3 scripts/test_parameter_store.py

# Check IAM permissions
aws iam get-user
```

**Migration Errors**
```bash
# Reset migrations (development only!)
docker-compose exec web flask db downgrade base
docker-compose exec web flask db upgrade

# Check migration history
docker-compose exec web flask db history
```

### Debug Mode

**Enable Debug Logging**
```bash
# In docker-compose.yml
environment:
  - FLASK_DEBUG=1
  - LOG_LEVEL=DEBUG

# Restart containers
docker-compose restart web
```

---

## 🤝 Contributing

This is a proprietary platform developed exclusively for Casa dos Insights®. External contributions are not accepted.

### Internal Development Workflow

1. Create feature branch from `main`
2. Develop with comprehensive tests
3. Ensure all tests pass: `pytest tests/`
4. Update documentation if needed
5. Submit for code review
6. Merge after approval

### Code Quality Standards

- Service-oriented architecture principles
- Comprehensive unit test coverage (>80%)
- Integration tests for critical workflows
- Type hints for complex functions
- Docstrings for all public methods
- Structured logging for business events

---

## 📄 License

**Proprietary Software** - All Rights Reserved

This software is proprietary to **Casa dos Insights®**. Unauthorized copying, distribution, modification, or use is strictly prohibited. This is not open-source software.

---

## 📞 Support

**Internal Team**
- Documentation: See `docs/` directory
- Technical Issues: Create internal issue ticket
- Security Concerns: Contact security team directly

**Infrastructure**
- AWS Issues: Check CloudWatch logs
- Database Issues: Review `logs/bmh_errors.log`
- Deployment Issues: See `docs/PROD_DEPLOYMENT.md`

---

## 🎯 Roadmap

**Planned Enhancements**
- [ ] CI/CD pipeline with GitHub Actions
- [ ] Kubernetes deployment manifests
- [ ] Multi-region active-active deployment
- [ ] Advanced monitoring dashboard (Grafana)
- [ ] API documentation with OpenAPI/Swagger
- [ ] Mobile-responsive PDF reports
- [ ] Data export API for integrations
- [ ] Automated backup and disaster recovery
- [ ] Performance profiling and APM integration

**Under Consideration**
- [ ] Multi-language support (English/Portuguese)
- [ ] Advanced analytics and trend visualization
- [ ] Patient portal for self-service access
- [ ] Integration with electronic health record systems

---

## 🏆 Technical Highlights

This platform demonstrates expertise in:

**Backend Engineering**
- Service-oriented architecture with clean separation of concerns
- Domain-driven design with bounded contexts
- Database optimization with connection pooling and query tuning
- Asynchronous task processing with APScheduler

**Security Engineering**
- Multi-layer security defense in depth
- Progressive rate limiting with abuse detection
- Secrets management with AWS Parameter Store
- Compliance-first development (LGPD/GDPR patterns)

**DevOps & Infrastructure**
- Infrastructure as Code with Docker Compose
- Automated deployment with health checks and rollback
- Environment parity between development and production
- Comprehensive monitoring and observability

**Software Quality**
- Test pyramid implementation (unit/integration/E2E)
- Specialized test runners for different scenarios
- Production environment testing
- Continuous validation of critical paths

**Performance Engineering**
- Intelligent caching with pattern-based invalidation
- Database query optimization and indexing
- Static asset optimization and CDN-ready
- Background job processing for heavy operations

---

**Built with expertise and dedication for Casa dos Insights® - 360BMH Platform**

*Professional-grade healthcare technology following industry best practices for security, scalability, maintainability, and clinical accuracy.*

# Every image that CI, CD and the screenshot workflow build.
# Build with: docker buildx bake -f docker-bake.hcl <target or group>
# (-f keeps docker-compose.yml out of it: bake would read its services as targets.)

# Base images (tag@digest) come from versions.env: export it first, as the workflows do.
variable "PYTHON_VERSION" {}
variable "NODE_VERSION" {}
variable "NGINX_VERSION" {}
# GitHub Actions sets these on every runner; the defaults are for local builds.
variable "GITHUB_REPOSITORY" { default = "bmh-forms-app" }
variable "GITHUB_SHA" { default = "dev" }
variable "RUNNER_ARCH" { default = "X64" }

# Each architecture keeps its own build cache.
variable "ARCH" { default = RUNNER_ARCH == "ARM64" ? "arm64" : "amd64" }

# CI builds the full group once: the application and Nginx images that are tested and published, and the tools image that tests them. Tools can also be built alone.
group "full" { targets = ["app", "nginx", "tools"] }

target "_common" {
  context = "."
  attest = ["type=provenance,disabled=true"]
  output = ["type=docker"]
  labels = {
    "org.opencontainers.image.revision" = GITHUB_SHA
    "org.opencontainers.image.source"   = "https://github.com/${GITHUB_REPOSITORY}"
  }
}

target "app" {
  inherits = ["_common"]
  dockerfile = "Dockerfile"
  target = "prod"
  tags = ["bmh-verify-web:test"]
  args = { PYTHON_VERSION = PYTHON_VERSION, NODE_VERSION = NODE_VERSION, BMH_VERSION = GITHUB_SHA }
  cache-from = ["type=gha,scope=app-${ARCH}"]
  cache-to = ["type=gha,mode=max,scope=app-${ARCH}"]
}

target "nginx" {
  inherits = ["_common"]
  dockerfile = "nginx/prod/Dockerfile"
  tags = ["bmh-verify-nginx:test"]
  args = { NGINX_VERSION = NGINX_VERSION }
  cache-from = ["type=gha,scope=nginx-${ARCH}"]
  cache-to = ["type=gha,mode=max,scope=nginx-${ARCH}"]
}

target "tools" {
  inherits = ["_common"]
  dockerfile = "Dockerfile"
  target = "dev"
  tags = ["bmh-verify-tools:test"]
  args = { PYTHON_VERSION = PYTHON_VERSION, NODE_VERSION = NODE_VERSION }
  cache-from = ["type=gha,scope=dev-${ARCH}"]
  cache-to = ["type=gha,mode=max,scope=dev-${ARCH}"]
}

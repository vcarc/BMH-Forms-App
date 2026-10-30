# Static checks for every Terraform root and module under infra/. No cloud access needed.
plugin "terraform" {
  enabled = true
  preset  = "recommended"
}

# Every input and output must say what it is for.
rule "terraform_documented_variables" {
  enabled = true
}
rule "terraform_documented_outputs" {
  enabled = true
}

# snake_case names for every block.
rule "terraform_naming_convention" {
  enabled = true
}

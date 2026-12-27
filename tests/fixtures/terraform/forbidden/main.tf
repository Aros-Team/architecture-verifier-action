# Forbidden resource fixture: comments and strings mentioning resource blocks are not resources.
terraform {
  required_version = ">= 1.5.0"
}

resource "example_forbidden_resource" "bad" {
  name = "this resource is forbidden"
}

resource "terraform_data" "allowed" {
  input = "resource \"example_forbidden_resource\" \"in_string\""
}

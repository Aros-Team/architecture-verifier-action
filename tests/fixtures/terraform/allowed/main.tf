# No forbidden resource blocks here, only mentions in comments and strings.
# resource "example_forbidden_resource" "commented_out" {}

terraform_data "example_service" {
  input = "resource \"example_forbidden_resource\" \"string_only\""
}

locals {
  note = "not a resource block"
}

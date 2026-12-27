# Example consumer Terraform: no forbidden resource types (EXAMPLE-ARCH-004 passes).
terraform_data "demo_service" {
  input = "demo"
}

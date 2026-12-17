# プロバイダの要らない terraform_data だけの見本
terraform {
  required_version = ">= 1.4"
}

resource "terraform_data" "example" {
  input = "見本"
}

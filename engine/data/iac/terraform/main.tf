# P12-D 验收夹具：故意不安全的 Terraform（公开桶 + 0.0.0.0/0 管理端口）。
# 期望命中：S3 公开 ACL / 未开加密 / 未开 versioning / 安全组对全网开 22。
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "5.0.0"
    }
  }
}

provider "aws" {
  region = "ap-east-1"
}

resource "aws_s3_bucket" "iac_fixture" {
  bucket = "aias-p12d-iac-fixture"
  acl    = "public-read"
}

resource "aws_security_group" "iac_fixture" {
  name        = "p12d-iac-fixture"
  description = "deliberately insecure fixture"

  ingress {
    description = "ssh from anywhere"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

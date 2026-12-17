variable "region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "name" {
  type        = string
  description = "Name prefix for all resources"
  default     = "cloudops"
}

variable "vpc_cidr" {
  type        = string
  description = "VPC CIDR block"
  default     = "10.40.0.0/16"
}

variable "enable_nat_gateway" {
  type        = bool
  description = "Create a NAT gateway for private subnets (incurs cost)"
  default     = false
}

variable "environment" {
  type        = string
  description = "Environment tag"
  default     = "development"
}

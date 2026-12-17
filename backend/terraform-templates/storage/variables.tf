variable "region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "bucket_name" {
  type        = string
  description = "Globally unique bucket name"
}

variable "environment" {
  type        = string
  description = "Environment tag"
  default     = "development"
}

variable "noncurrent_version_days" {
  type        = number
  description = "Days to keep old object versions"
  default     = 30
}

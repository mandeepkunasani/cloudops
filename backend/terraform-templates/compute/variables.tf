variable "region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "name" {
  type        = string
  description = "Name prefix"
  default     = "cloudops-app"
}

variable "subnet_ids" {
  type        = list
  description = "Private subnet IDs (from the networking template)"
}

variable "instance_type" {
  type        = string
  description = "EC2 instance type"
  default     = "t3.small"
}

variable "min_size" {
  type        = number
  description = "Minimum instances"
  default     = 1
}

variable "max_size" {
  type        = number
  description = "Maximum instances"
  default     = 3
}

variable "environment" {
  type        = string
  description = "Environment tag"
  default     = "development"
}

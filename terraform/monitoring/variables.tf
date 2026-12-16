variable "region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "name" {
  type        = string
  description = "Name prefix"
  default     = "cloudops"
}

variable "asg_name" {
  type        = string
  description = "Auto Scaling group to watch"
}

variable "alert_email" {
  type        = string
  description = "Email subscribed to alerts"
}

variable "cpu_threshold" {
  type        = number
  description = "CPU % alarm threshold"
  default     = 85
}

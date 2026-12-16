variable "region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "cluster_name" {
  type        = string
  description = "EKS cluster name"
  default     = "cloudops-eks"
}

variable "kubernetes_version" {
  type        = string
  description = "EKS Kubernetes version"
  default     = "1.31"
}

variable "subnet_ids" {
  type        = list
  description = "Private subnet IDs"
}

variable "node_instance_type" {
  type        = string
  description = "Node instance type"
  default     = "t3.medium"
}

variable "desired_nodes" {
  type        = number
  description = "Desired node count"
  default     = 2
}

variable "environment" {
  type        = string
  description = "Environment tag"
  default     = "development"
}

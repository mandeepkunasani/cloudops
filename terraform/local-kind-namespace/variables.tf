variable "kubeconfig_path" {
  type        = string
  description = "Path to kubeconfig (inside the backend container: /kube/config)"
  default     = "/kube/config"
}

variable "kube_context" {
  type        = string
  description = "kubeconfig context"
  default     = "kind-cloudops"
}

variable "namespace" {
  type        = string
  description = "Namespace to create"
  default     = "team-sandbox"
}

variable "cpu_quota" {
  type        = string
  description = "Total CPU requests allowed"
  default     = "2"
}

variable "memory_quota" {
  type        = string
  description = "Total memory requests allowed"
  default     = "4Gi"
}

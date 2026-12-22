variable "kubeconfig_path" {
  type        = string
  description = "Local kubeconfig path for the kind cluster."
  default     = "~/.kube/config"
}

variable "kube_context" {
  type        = string
  description = "Local kind context name."
  default     = "kind-reviewlens"
}

variable "namespace" {
  type        = string
  description = "Namespace managed by this local Terraform study."
  default     = "reviewlens-terraform-demo"
}

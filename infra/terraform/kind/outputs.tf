output "namespace" {
  description = "Terraform study namespace in the local kind cluster."
  value       = kubernetes_namespace_v1.study.metadata[0].name
}

output "configmap_name" {
  description = "ConfigMap managed by Terraform."
  value       = kubernetes_config_map_v1.study.metadata[0].name
}

output "scope" {
  description = "Explicit local-only scope; no cloud resources are provisioned."
  value       = "local kind cluster only"
}

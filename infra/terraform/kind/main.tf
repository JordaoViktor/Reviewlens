provider "kubernetes" {
  config_path    = var.kubeconfig_path
  config_context = var.kube_context
}

resource "kubernetes_namespace_v1" "study" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of"    = "reviewlens"
      "app.kubernetes.io/managed-by" = "terraform"
      "reviewlens.local/scope"       = "local-kind-study"
    }
  }
}

resource "kubernetes_config_map_v1" "study" {
  metadata {
    name      = "reviewlens-terraform-study"
    namespace = kubernetes_namespace_v1.study.metadata[0].name
    labels = {
      "app.kubernetes.io/managed-by" = "terraform"
    }
  }
  data = {
    environment   = "local-kind"
    purpose       = "Terraform validation study target (no cloud, no paid services)"
    managed_scope = "namespace-and-configmap-only"
  }
}

resource "kubernetes_resource_quota_v1" "study" {
  metadata {
    name      = "reviewlens-study-quota"
    namespace = kubernetes_namespace_v1.study.metadata[0].name
  }
  spec {
    hard = {
      "requests.cpu"    = "2"
      "requests.memory" = "2Gi"
      "limits.cpu"      = "4"
      "limits.memory"   = "4Gi"
      "pods"            = "20"
    }
  }
}

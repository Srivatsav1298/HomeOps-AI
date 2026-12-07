terraform {
  required_version = ">= 1.7.0"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.0" }
  }
}

provider "azurerm" { features {} }

resource "azurerm_resource_group" "homeops" {
  name     = var.resource_group_name
  location = var.location
}

resource "azurerm_container_registry" "homeops" {
  name                = var.acr_name
  resource_group_name = azurerm_resource_group.homeops.name
  location            = azurerm_resource_group.homeops.location
  sku                 = "Standard"
  admin_enabled       = false
}

resource "azurerm_kubernetes_cluster" "homeops" {
  name                = var.cluster_name
  location            = azurerm_resource_group.homeops.location
  resource_group_name = azurerm_resource_group.homeops.name
  dns_prefix          = var.cluster_name

  default_node_pool { name = "system" vm_size = var.node_vm_size node_count = var.node_count }
  identity { type = "SystemAssigned" }
  oidc_issuer_enabled       = true
  workload_identity_enabled = true

  network_profile { network_plugin = "azure" }
}

resource "azurerm_role_assignment" "aks_acr_pull" {
  principal_id                     = azurerm_kubernetes_cluster.homeops.kubelet_identity[0].object_id
  role_definition_name             = "AcrPull"
  scope                            = azurerm_container_registry.homeops.id
  skip_service_principal_aad_check = true
}

output "acr_login_server" { value = azurerm_container_registry.homeops.login_server }
output "cluster_name" { value = azurerm_kubernetes_cluster.homeops.name }

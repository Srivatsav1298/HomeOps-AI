variable "resource_group_name" {
  type    = string
  default = "homeops-production"
}
variable "location" {
  type    = string
  default = "westeurope"
}
variable "acr_name" {
  type        = string
  description = "Globally unique Azure Container Registry name."
}
variable "cluster_name" {
  type    = string
  default = "homeops-aks"
}
variable "node_vm_size" {
  type    = string
  default = "Standard_D2s_v5"
}
variable "node_count" {
  type    = number
  default = 2
}

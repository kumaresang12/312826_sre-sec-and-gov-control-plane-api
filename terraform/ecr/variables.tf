variable "aws_region" {
  description = "AWS region where ECR repositories will be created"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name for resource tagging (e.g. devops11, dev01, staging, prod)"
  type        = string
  default     = "devops11"
}

variable "ecr_repositories" {
  description = "Map of ECR repository names to create for the audit consumer applications"
  type        = map(string)
  default = {
    "sre-devops/audit-consumer-domain-event-router"     = "Domain event router"
    "sre-devops/audit-consumer-to-audit-events"          = "Audit events persister"
    "sre-devops/audit-consumer-to-decision-audit-events" = "Decision audit events persister"
  }
}

variable "image_tag_mutability" {
  description = "The tag mutability setting for the repositories"
  type        = string
  default     = "IMMUTABLE"
}

variable "scan_on_push" {
  description = "Whether images are scanned on push"
  type        = bool
  default     = true
}

variable "force_delete" {
  description = "Whether to delete the repository even if it contains images"
  type        = bool
  default     = false
}

variable "lifecycle_policy_max_image_count" {
  description = "Maximum number of untagged images to retain"
  type        = number
  default     = 30
}

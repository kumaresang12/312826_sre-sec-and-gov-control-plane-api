aws_region  = "us-east-1"
environment = "devops11"

ecr_repositories = {
  "sre-devops/audit-consumer-domain-event-router"     = "Domain event router"
  "sre-devops/audit-consumer-to-audit-events"          = "Audit events persister"
  "sre-devops/audit-consumer-to-decision-audit-events" = "Decision audit events persister"
}

image_tag_mutability             = "IMMUTABLE"
scan_on_push                     = true
force_delete                     = false
lifecycle_policy_max_image_count = 30

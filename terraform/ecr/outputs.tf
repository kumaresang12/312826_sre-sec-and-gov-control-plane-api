output "ecr_repository_urls" {
  description = "Map of ECR repository names to their URLs"
  value = {
    for name, repo in aws_ecr_repository.audit_consumers : name => repo.repository_url
  }
}

output "ecr_repository_arns" {
  description = "Map of ECR repository names to their ARNs"
  value = {
    for name, repo in aws_ecr_repository.audit_consumers : name => repo.arn
  }
}

output "ecr_registry_ids" {
  description = "Map of ECR repository names to their registry IDs"
  value = {
    for name, repo in aws_ecr_repository.audit_consumers : name => repo.registry_id
  }
}

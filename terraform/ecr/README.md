# ECR Repositories — Audit Consumer Applications

Terraform module that provisions AWS ECR repositories for the three audit consumer applications.

## Repositories Created

| ECR Repository | Consumer |
|---|---|
| `sre-devops/audit-consumer-domain-event-router` | Domain event router |
| `sre-devops/audit-consumer-to-audit-events` | Audit events persister |
| `sre-devops/audit-consumer-to-decision-audit-events` | Decision audit events persister |

## Usage

```bash
cd terraform/ecr

# Initialise Terraform
terraform init

# Preview the changes
terraform plan

# Apply (creates the ECR repositories)
terraform apply
```

To target a different environment, override via CLI:

```bash
terraform apply -var="environment=dev01" -var="aws_region=us-east-1"
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `aws_region` | `us-east-1` | AWS region |
| `environment` | `devops11` | Environment tag |
| `image_tag_mutability` | `IMMUTABLE` | Tag mutability |
| `scan_on_push` | `true` | Image scanning on push |
| `force_delete` | `false` | Allow deleting repos with images |
| `lifecycle_policy_max_image_count` | `30` | Max untagged images to retain |

## Outputs

| Output | Description |
|---|---|
| `ecr_repository_urls` | Repository URLs (for `docker push`) |
| `ecr_repository_arns` | Repository ARNs |
| `ecr_registry_ids` | Registry IDs |

# Bundled Terraform templates

Copy of `../../terraform` so the backend image (built from `backend/`) carries the templates on hosts like Render.
After changing `terraform/`, refresh it with `rm -rf backend/terraform-templates && cp -r terraform backend/terraform-templates`.

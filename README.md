# 312826_sre-sec-and-gov-control-plane-api

## Repository Overview

This is a monolithic repository for the Reinvention.AI project. 
The pipelines are seperated out into another repository 312826_ci-cd.

## Repository Rules and Restrictions

This repository has configured rules and restrictions to maintain code quality and consistency. Please familiarize yourself with these requirements before contributing.

---

## Branch Structure

### Main Branches

- **`main`** - Production-ready code. All releases are deployed from this branch.
- **`dev`** - Default branch for development. All feature branches should be created from and merged into `dev`.
- **`release`** - Gate keeper branch used for parallel integration and performance test.

### Feature Branches

All development work must be done in feature branches following the naming convention below.

---

## Code Review Requirements (CODEOWNERS)

This repository uses [CODEOWNERS](.github/CODEOWNERS) to automatically assign reviewers based on the files changed in your PR.

**What this means for you:**
- When you create a PR, specific team members will automatically be requested as reviewers
- You must obtain approval from the designated code owners before your PR can be merged
- Different parts of the codebase may have different reviewers assigned

---

## Branch Protection Rules

The `dev`, `release` and `main` branches are protected with the following rules:

### Pull Request Requirements:
- ✅ **Pull requests are mandatory** - You cannot push directly to `dev`, `release` or `main`
- ✅ **At least 1 approval required** - Your PR must be approved before merging
- ✅ **All conversations must be resolved** - No outstanding review comments allowed
- ✅ **Status checks must pass** - All CI/CD checks must succeed
- ✅ **Branches must be up to date** - Rebase or merge latest changes before merging your PR

---

## Repository Rulesets

### Code Quality and Security

The following automated checks are enforced on all PRs to `dev`, `release` and `main`:

- ✅ **Code scanning** - Security vulnerabilities are automatically detected
- ✅ **Code quality checks** - Quality gates from CI/CD must pass
- ✅ **GitHub Copilot code review** - Automated code review suggestions are provided

### Branch Protection

- ❌ **`dev`, `release` and `main` branches cannot be deleted** - These branches are permanently protected

### Branch Naming Convention

All feature branches must follow this naming pattern:

```
^(feat|fix|hotfix)\/RIAI-\d+-[A-Za-z0-9-]+$
```

**Valid branch names:**
- `feat/RIAI-123-add-user-authentication`
- `fix/RIAI-456-resolve-login-bug`
- `hotfix/RIAI-789-critical-security-patch`

**Invalid branch names:**
- `feature/new-login` ❌ (missing ticket number)
- `RIAI-123-fix` ❌ (missing type prefix)
- `feat/add-feature` ❌ (missing ticket number)

### File Restrictions

To keep the repository clean and performant, the following restrictions apply:

- ❌ **Maximum file size: 10 MB** - Larger files will be rejected
- ❌ **Blocked file types:** `.zip`, `.exe`
- ❌ **Blocked folders:** `bin/`, `obj/`, `node_modules/` (should be in `.gitignore`)

---

## CI/CD and Workflows

This repository orchestrates workflows from the separate CI/CD repository [312826_ci-cd](https://github.com/organization/312826_ci-cd).

### Automated Workflows

- Workflows automatically trigger on pushes to `main`, `release` or `dev` branches
- Manual workflow triggers are available via GitHub Actions UI
- Workflows call external repository pipelines for builds and deployments

---

## Development Workflow

### Starting New Work

1. **Always start from the latest `dev` branch:**
   ```bash
   git checkout dev
   git pull origin dev
   ```

2. **Create a feature branch** following the naming convention:
   ```bash
   git checkout -b feat/RIAI-<ticket-number>-<short-description>
   ```
   
   Example: `git checkout -b feat/RIAI-123-add-user-login`

3. **Make your changes** and commit with meaningful messages:
   ```bash
   git add .
   git commit -m "feat(RIAI-123): add user login functionality"
   ```

### Submitting Changes

4. **Push your branch** to the remote repository:
   ```bash
   git push -u origin feat/RIAI-<ticket-number>-<short-description>
   ```

5. **Create a Pull Request** targeting the `dev` branch:
   - Use a clear, descriptive PR title
   - Include the ticket number in the title (e.g., "RIAI-123: Add user login")
   - Provide a detailed description of your changes
   - Link to the related ticket/issue

### PR Review Process

6. **Wait for automated checks:**
   - Code scanning must pass
   - Code quality checks must succeed
   - GitHub Copilot will provide automated review comments

7. **Address review feedback:**
   - Respond to all code owner comments
   - Make requested changes
   - Resolve all conversation threads
   - Update your PR with new commits as needed

8. **Get approval:**
   - At least 1 approval from code owners is required
   - All automated checks must be green
   - All conversations must be resolved

9. **Merge your PR:**
   - Ensure your branch is up to date with `dev`
   - Use the merge strategy specified by your team (merge, squash, or rebase)

### Releasing to Production

10. **Releases to `main`** are handled through PRs from `dev` → `release` → `main`:
    - Only designated release managers create these PRs
    - The same review and approval process applies
    - Additional release notes may be required

---

## Getting Help

- **Questions about rules and restrictions?** Review this README or contact the DevOps team
- **Need access or permissions?** Contact your team lead or repository administrators
- **Experiencing issues with workflows?** Check the Actions tab or reach out to the CI/CD team

---

## Additional Resources

- [GitHub Pull Requests](https://docs.github.com/en/pull-requests)
- [CODEOWNERS Documentation](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)
- [Git Best Practices](https://git-scm.com/book/en/v2)

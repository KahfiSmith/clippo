# Clippo Repository Instructions

## Branches and Commits

- Work on a separate branch per feature or spike. Start from `master` unless the feature explicitly depends on another branch. Keep that dependency visible in the change description.
- Group commits by responsibility and rollback boundary. Use a separate commit for a substantial storage, API, media worker, UI, test, or documentation change when it can stand on its own. Keep directly coupled files, such as a manifest and its lockfile or a schema and migration, in the same commit.
- Use a short imperative subject that names the scope and change. Use the body for the reason, compatibility impact, rollback dependencies, or verification when those details matter.
- Check the staged diff before each commit and run the relevant checks. When reverting a change, inspect later commits for dependencies first. Use `git revert` on shared history and get explicit approval before rewriting published commits.

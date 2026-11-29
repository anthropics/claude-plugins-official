---
description: Cleans up all git branches marked as [gone] (branches that have been deleted on the remote but still exist locally), including removing associated worktrees.
---

## Your Task

You need to execute the following bash commands to clean up stale local branches that have been deleted from the remote repository.

## Commands to Execute

1. **First, prune remote-tracking refs so deleted branches are actually marked [gone]**
   Execute this command:
   ```bash
   git fetch --prune
   ```

   Without this, a branch deleted on the remote by someone else — which is what
   merging a PR with "delete source branch" does — is not marked `[gone]`
   locally, and the steps below will not see it.

2. **Next, list branches to identify any with [gone] status**
   Execute this command:
   ```bash
   git branch -v
   ```

   Note: Branches with a '+' prefix have associated worktrees and must have their worktrees removed before deletion.

3. **Next, identify worktrees that need to be removed for [gone] branches**
   Execute this command:
   ```bash
   git worktree list
   ```

4. **Finally, remove worktrees and delete [gone] branches (handles both regular and worktree branches)**
   Execute this command:
   ```bash
   # Process all [gone] branches, removing '+' prefix if present
   git branch -v | grep '\[gone\]' | sed 's/^[+* ]//' | awk '{print $1}' | while read branch; do
     echo "Processing branch: $branch"
     # Find and remove worktree if it exists. No --force: a worktree with
     # uncommitted changes is work that exists nowhere else.
     worktree=$(git worktree list | grep "\\[$branch\\]" | awk '{print $1}')
     if [ ! -z "$worktree" ] && [ "$worktree" != "$(git rev-parse --show-toplevel)" ]; then
       echo "  Removing worktree: $worktree"
       if ! git worktree remove "$worktree"; then
         echo "  SKIPPED: worktree has uncommitted changes — $worktree"
         continue
       fi
     fi
     # Delete with -d, not -D. A branch whose remote is gone has usually been
     # merged, but not always: a closed-without-merging PR, or commits made
     # after the last push, leave work that exists only here. -d refuses
     # exactly those; -D would delete them with no warning and no remaining ref.
     if git branch -d "$branch" 2>/dev/null; then
       echo "  Deleted: $branch"
     else
       echo "  SKIPPED: has commits not merged anywhere else — $branch"
     fi
   done
   ```

## Expected Behavior

After executing these commands, you will:

- Prune stale remote-tracking refs so `[gone]` is accurate
- See a list of all local branches with their status
- Identify and remove any worktrees associated with [gone] branches
- Delete the [gone] branches that are safe to delete
- Skip any branch holding unmerged commits or a worktree with uncommitted changes

Report which branches were deleted and which were skipped, with the reason. For
a skipped branch, `git log --oneline <default-branch>..<branch>` shows what it is
holding, so the user can decide whether to merge it or delete it with
`git branch -D`. Do not force-delete on their behalf.

If no branches are marked as [gone], report that no cleanup was needed.


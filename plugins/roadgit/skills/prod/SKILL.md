---
name: prod
description: Create the moving "prod" tag on the latest main commit, or move an existing prod tag forward to it — confirms first, records the previous commit for rollback, and first offers to rename a case-variant tag (Prod, PROD) to prod. Triggers on /roadgit:prod. The only sanctioned force-push, and it only ever touches the prod tag ref.
argument-hint: "[<sha>]"
disable-model-invocation: true
---

# /roadgit:prod — the moving prod tag

`prod` is one annotated tag that always points at what is deployed. `/roadgit:prod` creates it
on `main` HEAD if it does not exist, or moves it forward to `main` HEAD if it does.

## 1. Probe

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" prod-state            # target = HEAD
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" prod-state --target <sha>   # rollback
```

If `python3` is not found (usual on Windows), run the same command with `python`.

Run through the Bash tool. The target is `HEAD` unless `$ARGUMENTS` names a sha; `target_sha` in the
output is the only commit you may tag.

Non-empty `prod_variants`: run §1a before anything else, then come back here.

Refuse, with the reason in one line, unless all of these hold:

- `on_main` is true
- `clean` is true
- `main_synced` is true (run `/roadgit` first otherwise)
- `target_is_on_main_history` is true (never tag a commit that is not on main's history)
- forward move: `target_is_descendant_of_prod` is true, or `prod_sha` is null

A rollback is only ever an explicit `$ARGUMENTS` sha. Then `target_is_ancestor_of_prod` must be true
and the confirmation line says `rollback`. The `was <sha>` in the current prod tag message
(`git tag -n1 prod`) is the usual rollback target; tell the user that sha if they ask.

## 1a. Case variants first

The tag is lowercase `prod`. `prod_variants` lists tags spelled `Prod`, `PROD` and so on, locally or
on origin (Windows refs are case-insensitive files, so a variant can shadow `prod`). Each entry has
`name`, `sha`, `full_sha`, `where` (`local`, `origin` or `both`), and each side's commit:
`local_full_sha` and `origin_full_sha`, null where the tag is absent. `origin_prod_full_sha` (short:
`origin_prod_sha`) is the commit lowercase `prod` names on origin, null when origin has none.
Empty `prod_variants`: go to §2.

On Windows the probe's own fetch can materialise an origin `Prod` as a local tag (ref files are
case-insensitive), so `where` can read `both` for a tag nobody created locally. That is expected.

Apply the first rule that matches:

1. More than one variant: refuse, list each (`name`, `sha`, `where`), and stop.
2. `where` is `both` and `local_full_sha` differs from `origin_full_sha`: refuse, show both shas,
   and stop. Which commit is right is the user's call.
3. `origin_prod_full_sha` equals the variant's `full_sha`: origin already has `prod` on that commit,
   so only the variant goes. No create, no prod push. Print one line and **end the turn**:

   ```
   Delete tag <name> (prod is already on <sha> on origin)?
   ```

   On go / yes / y, in this order:

   ```
   git tag -d <name>                                      # only when where is local or both
   git push origin :refs/tags/<name>                      # only when where is origin or both
   ```

4. `origin_prod_full_sha` is set on another commit: refuse, show both (`<name>` at `<sha>`, origin
   `prod` at `origin_prod_sha`), say which one is newer is the user's call, and stop.
5. Otherwise, the rename. Print one line and **end the turn**:

   ```
   Rename tag <name> → prod (same commit <sha>)?
   ```

   On go / yes / y, in this order (`<full_sha>` is the variant's `full_sha`):

   ```
   git tag -d <name>                                      # only when where is local or both
   git tag -a prod <full_sha> -m "prod → <sha> (renamed from <name>)"
   git push origin refs/tags/prod:refs/tags/prod
   git push origin :refs/tags/<name>                      # only when where is origin or both
   ```

A step that fails: stop and report it; run nothing after it. Then re-run `prod-state` and continue
with the normal flow (§1 refusals, §2). Any other reply: "Not renaming." and stop.

These two tag deletes are the one sanctioned exception to the never-list: limited to a case variant
of `prod`, confirmed by the user's own message.

## 2. Confirm

Print one line and **end the turn**:

```
Move prod: <prod_sha> → <target_sha> (<n> commits)?
```

or, when `prod_sha` is null:

```
Create prod @ <target_sha>?
```

or, for a rollback:

```
Rollback prod: <prod_sha> → <target_sha>?
```

## 3. On go / yes / y

```
git tag -f -a prod <target_full_sha> -m "prod → <target_sha> (was <prod_sha or none>)"
git push -f origin refs/tags/prod:refs/tags/prod
```

The commit argument is mandatory (without it git tags HEAD, which is wrong for a rollback). The
explicit refspec avoids the ambiguity error when a branch named `prod` also exists.

Report: `prod → <target_sha>, was <prod_sha>. Rollback: /roadgit:prod <prod_sha>.`

Any other reply is a no. Say "Not moving prod." and stop.

## Never

- Force-push anything other than the single ref `refs/tags/prod`.
- Move `prod` without the confirmation line answered go / yes / y in the user's own message.
- Move `prod` backwards without an explicit `<sha>` argument, or onto any commit off main's history.
- Touch V-tags. That is `/roadgit:vtag`.
- Delete any tag other than a case variant of `prod` during the rename, or delete one without the
  `Rename tag …?` or `Delete tag …?` line answered go / yes / y in the user's own message.

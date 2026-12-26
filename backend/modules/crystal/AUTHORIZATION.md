# Shared Crystal workspace

This installation uses one shared workspace, `crystal`, independently of projects
and organizations. There is no tenant selector. All active Crystal members can
read its resources, including records created by other members. Owners and editors
can write; viewers cannot. Application administrators, organization members and
record creators gain no implicit Crystal access.

Every operational table carries a server-selected workspace ID, enforced by a
check constraint. Collection, item, history, runtime-token and worker queries
constrain that workspace. Linked station, model, recipe, deployment, inspection
and evidence records must resolve within it before writes or storage access.

The membership migration maps existing resources to this shared workspace without
granting any memberships. An installation operator must explicitly provision
existing application users after applying the migration:

```sh
backend/.venv/bin/python -m backend.scripts.crystal_membership --user-id USER_ID --role owner
backend/.venv/bin/python -m backend.scripts.crystal_membership --user-id USER_ID --role viewer
backend/.venv/bin/python -m backend.scripts.crystal_membership --user-id USER_ID --revoke
```

This privileged administration command uses the installation's database credentials;
it is not an application endpoint. Owners and editors have the same operational
write permissions. Membership administration is reserved for installation operators.
No database changes are made merely by installing the script.

Runtime bearer tokens identify one camera in the shared workspace. The registering
user must retain active owner/editor membership; revocation or downgrade blocks
subsequent runtime authentication. Registration requires application authentication
and Crystal write permission. Tokens cannot select another camera or workspace.

Inspection evidence and camera previews are served through authorized resource
lookups. Crystal does not expose a presigned-download endpoint or accept arbitrary
object keys from a browser. Object storage must remain private; application checks
cannot revoke a previously public object or an externally issued presigned URL.

A future multi-factory deployment needs a separate migration and explicit scope
selection. Adding a second workspace or interpreting organization headers as Crystal
scope is unsupported by this policy.

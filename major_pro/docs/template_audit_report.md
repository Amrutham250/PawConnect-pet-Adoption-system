# PawConnect template audit

**Audit date:** 2026-10-25  
**Scope:** Read-only review of `templates/`, Flask app setup and routes, template references, static JavaScript files, and the existing pytest suite.

## 1. Total number of templates

There are **50 `.html` templates** in `templates/`. All are directly under that directory; no template subdirectories were found. File sizes below are filesystem byte sizes.

The audit found:

- **48 directly rendered templates** (including pages rendered through shared helper functions).
- **1 indirectly used template:** `base.html`, inherited by 46 templates.
- **1 possibly unused template:** `index.html`, which is empty and has no in-project reference found.
- **0 confirmed unused templates.**
- **0 exact duplicate files by SHA-256.**

### Complete template inventory

| Relative path | Size (bytes) | Identifiable purpose | Template kind | Jinja dependency / constructs | Audit class |
|---|---:|---|---|---|---|
| `address_details.html` | 1652 | Adopter address step | Form page | Extends `base.html` | A |
| `admin_active_users.html` | 6305 | Admin active-user analytics | Admin page | Extends `base.html` | A |
| `admin_adopters.html` | 2740 | Admin adopter management | Admin page | Extends `base.html` | A |
| `admin_analytics_users.html` | 2366 | Admin user analytics by status | Admin page | Extends `base.html` | A |
| `admin_dashboard.html` | 1228 | Admin dashboard | Dashboard page | Extends `base.html` | A |
| `admin_login.html` | 1625 | Admin credential login | Login form | Extends `base.html` | A |
| `admin_shelters.html` | 5679 | Shelter management and review | Admin page with review forms | Extends `base.html` | A |
| `admin_veterinarians.html` | 4896 | Veterinarian management and review | Admin page with review forms | Extends `base.html` | A |
| `adopter_notifications.html` | 2707 | Adopter notifications | Adopter page | Extends `base.html` | A |
| `adopter_pet_health.html` | 2020 | Adopter pet-health records | Adopter page | Extends `base.html` | A |
| `adopter_profile.html` | 16003 | Adopter personal/profile management | Role-specific profile form | Extends `base.html` | A |
| `adoption_guidelines.html` | 4445 | Adopter guidelines step | Information/confirmation page | Extends `base.html` | A |
| `adoption_info.html` | 4225 | Adopter adoption-preference step | Form page | Extends `base.html` | A |
| `adoption_requests.html` | 2865 | Adopter's adoption requests | Adopter page | Extends `base.html` | A |
| `appointments.html` | 12091 | Adopter appointment workflow | Adopter page; local `appointment_table` macro | Extends `base.html` | A |
| `base.html` | 6634 | Shared HTML shell, navigation, content blocks | Shared layout | Inherited by 41 templates directly and five shelter pages through `shelter_dashboard.html` | B |
| `care_planner.html` | 6323 | Adopter care-planner tasks | Adopter page; local `task_section` macro | Extends `base.html` | A |
| `create_profile.html` | 3738 | Adopter profile creation | Form page | Extends `base.html` | A |
| `dashboard.html` | 3956 | General dashboard and role choice | Dashboard/onboarding page | Extends `base.html` | A |
| `find_pet.html` | 5150 | Adopter pet discovery | Adopter page | Extends `base.html` | A |
| `home.html` | 10878 | Public home page | Standalone full page | No inheritance or include/import directives | A |
| `hub_action_page.html` | 1966 | Shared adopter action/empty-state page; currently My Pets | Reusable page | Extends `base.html`; conditional content | A |
| `index.html` | 0 | No content found | Empty file; no identifiable page type | No Jinja directives or references found | C |
| `lifestyle_info.html` | 5513 | Adopter lifestyle step | Form page | Extends `base.html` | A |
| `login.html` | 2565 | Name-and-phone OTP login | Login form | Extends `base.html` | A |
| `my_pet_hub.html` | 1299 | Adopter hub landing | Adopter dashboard page | Extends `base.html` | A |
| `my_profile.html` | 5926 | Non-adopter/role-specific profile view | Profile page | Extends `base.html` | A |
| `password_login.html` | 2195 | Account-name/email and password login | Login form | Extends `base.html` | A |
| `registration_status.html` | 995 | Pending/rejected registration status | Status page | Extends `base.html` | A |
| `select_companion.html` | 4494 | Adopter companion preference selection | Form page | Extends `base.html` | A |
| `shelter_adoption_management.html` | 5184 | Shelter post-approval adoption management | Shelter page; local `adoption_table` macro | Extends `shelter_dashboard.html`, which extends `base.html` | A |
| `shelter_adoption_requests.html` | 7666 | Shelter adoption request review/detail | Shelter page | Extends `shelter_dashboard.html`, which extends `base.html` | A |
| `shelter_dashboard.html` | 2885 | Shelter dashboard and shared shelter page shell | Dashboard/shared layout | Extends `base.html` | A |
| `shelter_notifications.html` | 2538 | Shelter notifications | Shelter page | Extends `shelter_dashboard.html`, which extends `base.html` | A |
| `shelter_pets.html` | 5960 | Shelter pet listings and management | Shelter form/list page | Extends `shelter_dashboard.html`, which extends `base.html` | A |
| `shelter_profile.html` | 10398 | Shelter profile management | Shelter profile form | Extends `shelter_dashboard.html`, which extends `base.html` | A |
| `shelter_registration.html` | 7569 | Multi-step shelter registration | Registration form | Extends `base.html` | A |
| `toys_play.html` | 4742 | Pet/toy play page | Feature page | Extends `base.html` | A |
| `verification.html` | 2030 | Adopter verification step | Form/status page | Extends `base.html` | A |
| `verify_otp.html` | 1480 | OTP verification | Authentication form | Extends `base.html` | A |
| `veterinarian_appointment_detail.html` | 3167 | Veterinarian appointment detail | Veterinarian page | Extends `base.html` | A |
| `veterinarian_appointments.html` | 4197 | Veterinarian appointment list | Veterinarian page; local `appointment_table` macro | Extends `base.html` | A |
| `veterinarian_dashboard.html` | 942 | Veterinarian dashboard | Dashboard page | Extends `base.html` | A |
| `veterinarian_hub_placeholder.html` | 648 | Supported veterinarian hub placeholder modules | Dynamic placeholder page | Extends `base.html` | A |
| `veterinarian_medical_records.html` | 7501 | Veterinarian medical-record management | Veterinarian form/list page | Extends `base.html` | A |
| `veterinarian_notifications.html` | 2722 | Veterinarian notifications | Veterinarian page | Extends `base.html` | A |
| `veterinarian_profile.html` | 19925 | Veterinarian profile and document details | Veterinarian profile form | Extends `base.html` | A |
| `veterinarian_registration.html` | 20706 | Multi-step veterinarian registration | Registration form | Extends `base.html` | A |
| `veterinarian_vaccination_records.html` | 7471 | Veterinarian vaccination-record management | Veterinarian form/list page | Extends `base.html` | A |
| `welcome.html` | 1405 | Public welcome/entry page | Standalone full page | No inheritance or include/import directives | A |

**Class key:** A = confirmed in use; B = indirectly used; C = possibly unused. Sizes are the observed on-disk sizes; no templates were edited.

## 2. Confirmed active templates

These templates have a literal `render_template()` reference in `main.py` or a registered route module. For details and route paths, see the dependency map below.

`address_details.html`, `admin_active_users.html`, `admin_adopters.html`, `admin_analytics_users.html`, `admin_dashboard.html`, `admin_login.html`, `admin_shelters.html`, `admin_veterinarians.html`, `adopter_notifications.html`, `adopter_pet_health.html`, `adopter_profile.html`, `adoption_guidelines.html`, `adoption_info.html`, `adoption_requests.html`, `appointments.html`, `care_planner.html`, `create_profile.html`, `dashboard.html`, `find_pet.html`, `home.html`, `hub_action_page.html`, `lifestyle_info.html`, `login.html`, `my_pet_hub.html`, `my_profile.html`, `password_login.html`, `registration_status.html`, `select_companion.html`, `shelter_adoption_management.html`, `shelter_adoption_requests.html`, `shelter_dashboard.html`, `shelter_notifications.html`, `shelter_pets.html`, `shelter_profile.html`, `shelter_registration.html`, `toys_play.html`, `verification.html`, `verify_otp.html`, `veterinarian_appointment_detail.html`, `veterinarian_appointments.html`, `veterinarian_dashboard.html`, `veterinarian_hub_placeholder.html`, `veterinarian_medical_records.html`, `veterinarian_notifications.html`, `veterinarian_profile.html`, `veterinarian_registration.html`, `veterinarian_vaccination_records.html`, and `welcome.html`.

## 3. Indirectly used templates

- **`base.html` — shared layout.** It is not rendered directly by a route, but 41 templates extend it directly and five shelter pages inherit it through `shelter_dashboard.html`, for 46 descendants total. It provides the document shell, shared CSS, top navigation, role-specific sidebar/navigation, and common blocks. Removing it would break those pages.
- **Shelter child pages inherit through `shelter_dashboard.html`.** `shelter_adoption_requests.html`, `shelter_adoption_management.html`, `shelter_notifications.html`, `shelter_pets.html`, and `shelter_profile.html` extend `shelter_dashboard.html`; that template in turn extends `base.html`. `shelter_dashboard.html` is also rendered directly for the shelter dashboard.

No `{% include %}`, `{% import %}`, or `{% from %}` directives were found. Three templates define macros locally: `appointments.html` (`appointment_table`), `care_planner.html` (`task_section`), and `shelter_adoption_management.html` (`adoption_table`). No other template imports those macros.

## 4. Possibly unused templates

### `index.html` — possibly unused; empty

- **Evidence:** exactly 0 bytes; no route or application `render_template()` reference; no Jinja dependency; no in-project template reference found. The only `index.html` text matches came from installed Flask/pip documentation under `.venv`, not PawConnect.
- **Searches/files inspected:** all 50 templates and their Jinja dependencies; `main.py`; every Python file under `routes/`; in-project `.py`, `.html`, `.js`, `.css`, and `.md` sources for the filename. `app.py` and root-level application configuration files were not present; `main.py` is the root Flask app module.
- **Route reference:** none found.
- **Template dependency:** none found.
- **Could deletion break a feature?** No in-project path has been found that would render or inherit it. An external deployment script, plugin, test outside this workspace, or a developer tool could still explicitly request `index.html`; such consumers are not provable from the checked source.
- **Additional confirmation:** search deployment/runtime configuration and any external scripts or integrations that are not part of this workspace. If none consume it, this is the sole cleanup candidate.
- **Assessment:** likely an empty scaffold/default artifact, but **not confirmed unused**. Confidence that it is unused by the inspected application: **high (0.90)**; confidence that deleting it is safe across consumers outside the workspace: **medium (0.70)**.

## 5. Potential duplicates

No templates have identical SHA-256 hashes. Several groups have some visual or content overlap, but the inspected route usage, context, role logic, and forms show separate purposes; no merge is recommended:

- **`login.html`, `password_login.html`, `admin_login.html`:** separate OTP name/phone, account-name/email/password, and Admin credential workflows, each with a different route and form.
- **`dashboard.html`, `admin_dashboard.html`, `shelter_dashboard.html`, `veterinarian_dashboard.html`:** separate role and onboarding/dashboard contexts. The shelter dashboard is also a parent layout; it is not interchangeable with the other dashboards.
- **`my_profile.html` and `adopter_profile.html`:** the `/my-profile` handler selects different templates based on the persisted/current role. They are not redundant copies.
- **`admin_active_users.html` and `admin_analytics_users.html`:** the analytics route selects the active-user page for active status and a different status/category page otherwise.
- **`appointments.html` and `veterinarian_appointments.html`:** adopter booking/appointment management and veterinarian appointment workflow, respectively.
- **`shelter_adoption_requests.html` and `shelter_adoption_management.html`:** incoming requests and post-approval adoption management are separate shelter workflows.
- **`shelter_registration.html` and `veterinarian_registration.html`:** different registration forms and data requirements.

These pages should remain separate unless a future, behavior-aware redesign proves a shared implementation is safe.

## 6. Legacy or outdated templates

No template is established as legacy or outdated by the inspected application evidence. In particular, `index.html` is unreferenced and empty, but there is not enough evidence to determine when or why it was added. Its status is therefore **possibly unused**, not confirmed legacy.

`hub_action_page.html` and `veterinarian_hub_placeholder.html` contain placeholder/coming-soon messaging in some contexts, but both are rendered through active routes. Their placeholder wording does not make the files obsolete.

## 7. Unresolved templates

No template remains unresolved at the in-project route/dependency level. The only external-consumer uncertainty is `index.html`, described above.

## 8. Template dependency and route map

### App setup and route discovery

- `main.py` creates the Flask app with `template_folder="templates"` and `static_folder="static"`, then registers `auth_bp`, `pet_bp`, `adoption_bp`, and `notification_bp`.
- The active URL map was inspected from `create_app()`. Route handlers are implemented in `routes/auth.py`, `routes/pet.py`, `routes/adoption.py`, and `routes/notification.py`.
- `routes/admin.py`, `routes/adopter.py`, `routes/appointment.py`, `routes/petcarepartner.py`, `routes/shelter.py`, and `routes/veterinarian.py` are empty in this workspace and do not register routes. The active role workflows are in the registered modules listed above.
- No Admin geography route or geography template was found. `tests/test_admin_geography.py` explicitly asserts that `/admin/analytics/geography` and `/admin/analytics/geography/adopter` return 404 and that the current Admin pages do not show a Geography section.
- No `app.py` exists at the project root. `main.py` is the root Flask entry point inspected.
- No `render_template_string()`, Jinja environment `get_template()`, or dynamically constructed template name was found in the application code. Literal template names were found at all discovered rendering sites.
- No Flask error handler or separately rendered error template was found in the inspected application modules.

### Routes and their templates

| Workflow / route | Template(s) | Rendering path |
|---|---|---|
| `/` | `welcome.html` | `main.py` `home` |
| `/home` | `home.html` | `main.py` `home_page` |
| `/login` | `login.html` | `routes/auth.py` `login` |
| `/admin-login` | `admin_login.html` | `routes/auth.py` `admin_login` |
| `/password-login` | `password_login.html` | `routes/auth.py` `password_login` |
| `/verify-otp` | `verify_otp.html` | `routes/auth.py` `verify_otp` |
| `/dashboard`, `/role-choice` | `dashboard.html` | `dashboard`; role choice also renders the same page |
| `/admin-dashboard` | `admin_dashboard.html` | `admin_dashboard` |
| `/admin/adopters` | `admin_adopters.html` | `admin_adopters` |
| `/admin/shelters` | `admin_shelters.html` | `admin_shelters` |
| `/admin/veterinarians` | `admin_veterinarians.html` | `admin_veterinarians` |
| `/admin/analytics/users` and `/admin/analytics/users/<status>` | `admin_active_users.html` or `admin_analytics_users.html` | `admin_analytics_users` selects based on status |
| `/veterinarian-registration` | `veterinarian_registration.html` | `veterinarian_registration` |
| `/create-profile` | `create_profile.html` | `create_profile`, including its validation/render branches |
| `/address-details` | `address_details.html` | `address_details` |
| `/adoption-info` | `adoption_info.html` | `adoption_info` |
| `/lifestyle-info` | `lifestyle_info.html` | `lifestyle_info` |
| `/adoption-guidelines` | `adoption_guidelines.html` | `adoption_guidelines` |
| `/verification` | `verification.html` | `verification`, including validation/render branches |
| `/my-pet-hub`, `/adopter-dashboard` | `my_pet_hub.html` | shared `my_pet_hub` handler |
| `/find-pet` | `find_pet.html` | `find_pet` |
| `/adoption-requests` | `adoption_requests.html` | adopter `adoption_requests` |
| `/my-pets` | `hub_action_page.html` | `my_pets`; uses shared generic action-page rendering |
| `/pet-health` | `adopter_pet_health.html` | `pet_health` |
| `/appointments` | `appointments.html` | adopter `appointments` |
| `/care-planner` | `care_planner.html` | `care_planner` |
| `/notifications` | `adopter_notifications.html` | adopter `notifications` |
| `/toys-play` | `toys_play.html` | `toys_play` |
| `/registration-status` | `registration_status.html` | `registration_status` |
| `/shelter-dashboard`, `/shelter-hub/<module>` | `shelter_dashboard.html` | shared shelter hub renderer, `_render_shelter_hub` |
| `/shelter/pets` and pet-management actions | `shelter_pets.html` | shared `_render_manage_pets` |
| `/shelter/adoption-requests` and request detail | `shelter_adoption_requests.html` | `routes/adoption.py` `shelter_requests` and `shelter_request_detail` |
| `/shelter/adoption-management` | `shelter_adoption_management.html` | `routes/adoption.py` `shelter_adoption_management` |
| `/shelter/notifications` | `shelter_notifications.html` | `routes/notification.py` `shelter_notifications` |
| `/shelter/my-profile` | `shelter_profile.html` | `shelter_profile` |
| `/veterinarian-dashboard` | `veterinarian_dashboard.html` | `veterinarian_dashboard` |
| `/veterinarian/appointments` | `veterinarian_appointments.html` | `veterinarian_appointments` |
| `/veterinarian/appointments/<id>` | `veterinarian_appointment_detail.html` | `veterinarian_appointment_detail` |
| `/veterinarian-hub/medical-records` and edit | `veterinarian_medical_records.html` | shared medical-record renderer |
| `/veterinarian-hub/vaccination-records` and edit | `veterinarian_vaccination_records.html` | shared vaccination-record renderer |
| `/veterinarian/notifications` | `veterinarian_notifications.html` | `routes/notification.py` `veterinarian_notifications` |
| `/veterinarian-hub/my-profile` | `veterinarian_profile.html` | `veterinarian_profile` |
| `/veterinarian-hub/<module>` | `veterinarian_hub_placeholder.html` | dynamic route accepts the supported `notifications` and `my-profile` module values |
| `/my-profile` | `adopter_profile.html` or `my_profile.html` | `my_profile` selects by role |
| `/select-companion` | `select_companion.html` | `select_companion`, including success/render branches |
| `/shelter-registration` | `shelter_registration.html` | `shelter_registration` |

Several templates are reached through helper functions rather than directly from the route body: `_render_hub_action_page`, `_render_shelter_hub`, `_render_manage_pets`, and the veterinarian record renderers. These paths were included in the route/render trace.

### Template-to-template dependencies

- `base.html` is the shared ancestor of 46 templates: 41 directly declare `{% extends "base.html" %}` and five shelter pages extend `shelter_dashboard.html`, which in turn extends `base.html`.
- `shelter_dashboard.html` extends `base.html`; its five shelter child pages listed above inherit its layout and then `base.html`.
- `home.html` and `welcome.html` are standalone full-page templates and are directly routed.
- `index.html` is empty and has no dependency directives.
- Macros are local to their own templates; no macro import/export dependency exists.

Template forms and links use `url_for()` for the workflows inspected. There are no `.js` files under `static/`; template behavior inspected here is primarily server-rendered and inline. No email-specific template rendering path was found in the application Python files.

## 9. Routes or workflows that may be affected by cleanup

The only plausible cleanup candidate is `index.html`. No current Flask route or in-project template loads it, so the inspected Flask workflows show no dependency. A cleanup change could still affect an uninspected external consumer; verify deployment scripts, IDE helpers, or integrations before deleting it.

Removing or renaming any other template would affect one or more directly mapped workflows or shared inheritance:

- Removing `base.html` affects nearly the entire site.
- Removing `shelter_dashboard.html` affects the shelter dashboard and all five shelter child pages.
- Removing a direct-render template affects the route shown in the dependency map.
- Removing a role-specific page can break the role-based `/my-profile` or analytics template selection even when another similarly named page remains.

No route, template, database, or uploaded file was changed during this audit.

## 10. Test results

The configured project virtual environment was used:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Result: **195 passed in 36.02 seconds.** No failures were reported. Existing tests cover a range of route rendering and workflows, including login, registration, role hubs, Admin review/analytics, notifications, appointments, and pet management; this is not a dedicated render test for every individual template.

## 11. Recommended cleanup list

1. **No immediate deletion.**
2. If cleanup is later authorized, investigate only `templates/index.html` first. Confirm no external/deployment consumer references it; if confirmed, remove the zero-byte file in a separate reviewed change.
3. Do not merge or remove the role-specific, workflow-specific, shared-layout, helper-rendered, or placeholder templates identified above based only on visual similarity or a lack of direct route references.

**Confirmed unused:** none.  
**Probably/possibly unused:** `index.html` only; in-project evidence is strong, external-consumer status is unverified.  
**Deletion confidence for `index.html`:** medium overall; high within inspected app source, lower for consumers outside the workspace.

## 12. Files that must be preserved

Preserve all directly routed templates, `base.html`, and `shelter_dashboard.html`. In particular, preserve role-specific auth, Admin, Adopter, Shelter, and Veterinarian templates even if they share visual patterns. Also preserve templates used through helper renderers and templates used only for a route's conditional/status branch.

No other HTML template is recommended for deletion by this audit.

## 13. Overall conclusion

The inspected app uses **49 of 50** templates: 48 are directly rendered and `base.html` is indirectly used as a shared parent. There is one strong but not definitive unused candidate, the empty `index.html`. No exact duplicate templates were found, and the apparent similarities correspond to distinct roles or workflows. The safe outcome is to retain all templates until the external-reference check for `index.html` is complete. No template cleanup has been performed.

# Security Baseline and Upgrade Plan

## Present controls

- Flask-Login authentication
- Password hashes through Werkzeug
- CSRF-enabled Flask-WTF forms
- HttpOnly and SameSite session configuration
- Account `is_active` login check

## Required before production

- Remove the development secret fallback in production and require `SECRET_KEY` from the environment.
- Add secure cookies, HTTPS/HSTS, CSP, frame, referrer and content-type headers.
- Add rate limits and login throttling.
- Implement permission-enforced RBAC for ADMIN, MANAGER, ANALYST and WAREHOUSE_OPERATOR on every protected route.
- Add server-side audit logs, session revocation, upload validation and security tests.

Hidden UI controls are not authorization; all permissions will be enforced by route/service checks.

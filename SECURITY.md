# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please do not open a public issue. Report it privately through
[GitHub security advisories](https://github.com/svalsemey/hassio-tapo-kasa/security/advisories/new),
with the steps to reproduce it and its impact.

## How the integration handles your data

- The integration talks to the devices over the local network only: it never
  contacts the TP-Link cloud, and works with devices kept off the internet.
- The TP-Link account credentials and the camera account credentials are stored
  by Home Assistant in the config entry: protect the Home Assistant instance
  and its backups accordingly.
- The integration never logs credentials, session keys nor stream URLs holding
  them.
- Diagnostics redact the credentials and the identifiers of the devices. Review
  the file before attaching it to a public issue.
- The devices present a self-signed certificate that cannot be verified, and
  their RTSP streams and ONVIF events are not encrypted: keep them on a trusted
  local network, and do not expose their ports to the internet.
- Recordings are served to authenticated Home Assistant users only.

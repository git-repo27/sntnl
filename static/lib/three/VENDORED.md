# Vendored three.js — provenance record

- Version: **r185** (pinned)
- Files (pristine, byte-identical to the official distribution — verified by
  independent re-download + sha256 compare on 2026-07-05/06):
  - `three.module.js` <- `https://raw.githubusercontent.com/mrdoob/three.js/r185/build/three.module.min.js`
    SHA256: `86bcee248b64f44bcfc23c331ae74619061957d59cab040171dcb6fb5900beb6`
  - `three.core.min.js` <- `https://raw.githubusercontent.com/mrdoob/three.js/r185/build/three.core.min.js`
    (required at runtime by three.module.min.js)
    SHA256: `05b2609338c76cd65daf74f3ac515bc9a5045e1b3b33edc07d8c9bd55250fa90`
  - `LICENSE` — MIT, from the same tag.
- Rule: NEVER hand-edit these files (an earlier automated pass stripped
  `http(s):` prefixes inside them, silently breaking the XHTML
  `createElementNS` namespace URI — caught by the hash check). Upgrades =
  re-download from the official tag, re-verify sha256, update this record.

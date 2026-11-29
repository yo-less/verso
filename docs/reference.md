# Reference (experimental)

Reference is a separate, opt-in catalogue for consulting PDF textbooks, solutions and companion documents. It does not import files into Calibre.

Mount a directory read-only at /reference (or set VERSO_REFERENCE_ROOT). For example:

    - ./reference:/reference:ro

Enable it and scan from Administration → Reference. The first directory below the scan root defines a collection; its mount-relative path is the permission key. Nested folders group related resources. PDFs directly in the scan root form one unsorted collection. Filenames can be arbitrary. The admin editor lets you assign titles, types and matching resource groups within a collection. File paths and bytes are unchanged.

Administrators with viewer permission can access every enabled collection. For other authenticated viewer accounts, Reference is denied by default. Grant section access and specific collections in Administration → Users → Section access or Administration → Reference. New collections require explicit grants. Put restricted solutions in a separate first-level collection. Sharing a collection shares every PDF within it. Changing the configured scan root clears grants; replacing the underlying mount with unrelated content also requires reviewing grants. Newsstand is independently permissioned, with existing viewer accounts allowed by default. Users may hide permitted optional sections in Profile → Navigation preferences. Hiding a section is not revocation.

PDF requests, reader pages and progress writes check permissions on the server, use the existing range-capable reader and private no-store responses. Reference metadata, ACLs and progress are saved in /config/reference.db; back it up. Access revocation cannot recover bytes already delivered to a browser.

Phase 1 provides catalogue metadata search, not OCR or cross-document full-text search. Existing PDF.js search works on text-bearing PDFs. Next: shared document registry and page-level extraction, optional separate OCR worker with English/French/German and formula recognition, ACL-filtered FTS5 index, searchable derivatives and linked page/exercise navigation. Benchmark on actual mixed layouts before choosing model dependencies. Never modify originals or add model weights to the main image.

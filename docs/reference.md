# Reference (experimental)

Reference is a separate, opt-in catalogue for consulting PDF textbooks, solutions and companion documents. It does not import files into Calibre.

Mount a directory read-only at /reference (or set VERSO_REFERENCE_ROOT). For example:

    - ./reference:/reference:ro

Enable it and scan from Administration → Reference. The first directory below the scan root defines a collection; its mount-relative path is the permission key. Nested folders group related resources. PDFs directly in the scan root form one unsorted collection. Filenames can be arbitrary. The admin editor lets you assign titles, types and matching resource groups within a collection. File paths and bytes are unchanged.

Administrators with viewer permission can access every enabled collection. For other authenticated viewer accounts, Reference is denied by default. Grant section access and specific collections in Administration → Users → Section access or Administration → Reference. New collections require explicit grants. Put restricted solutions in a separate first-level collection. Sharing a collection shares every PDF within it. Changing the configured scan root clears grants; replacing the underlying mount with unrelated content also requires reviewing grants. Newsstand is independently permissioned, with existing viewer accounts allowed by default. Users may hide permitted optional sections in Profile → Navigation preferences. Hiding a section is not revocation.

PDF requests, reader pages and progress writes check permissions on the server, use the existing range-capable reader and private no-store responses. Reference metadata, ACLs and progress are saved in /config/reference.db; back it up. Access revocation cannot recover bytes already delivered to a browser.

Phase 1 provides catalogue metadata search, not OCR or cross-document full-text search. Existing PDF.js search works on text-bearing PDFs. Next: shared document registry and page-level extraction, optional separate OCR worker with English/French/German and formula recognition, ACL-filtered FTS5 index, searchable derivatives and linked page/exercise navigation. Benchmark on actual mixed layouts before choosing model dependencies. Never modify originals or add model weights to the main image.

## Folder selection, document metadata and linked references
Use Administration → Reference → Available folders to explicitly select which PDF-containing folders are indexed. Each checkbox selects PDFs directly in that folder; nested folders are independent. After the first saved selection, newly discovered folders require opt-in. Deselecting deactivates documents without removing original files, metadata, progress or companion links. Existing unrestricted installations keep their previous behaviour until a selection is saved. Changing the scan root resets selection and grants.

Each PDF has an individual detail page and editable bibliographic metadata (authors, publisher, date, ISBN, language, edition, description). Metadata search searches those fields and catalogue fields. Administrators may explicitly search the existing configured external metadata providers with a title or ISBN, then review and save a candidate. Only the entered query is sent; no PDF upload or automatic provider lookup. Cover previews are first-page renders cached locally.

Create a linked Reference page from the main textbook's detail page by selecting individual companion documents across collections. The main document's access is required to see the Reference page; companions are filtered independently by their own ACL. No metadata, count or direct link for an unauthorized companion is exposed. Separate companion document pages and file permissions remain intact. The first version maps documents, not individual page or exercise numbers.

# Security

Clippo targets a single user on a local machine. Video files, transcripts, fonts, templates, and user-entered text cross the application's trust boundary.

| Risk | Planned control |
| --- | --- |
| Cross-origin requests to localhost | Bind to loopback, validate Host and Origin, and require a nonce for mutations |
| File access outside managed storage | Confine paths to the storage root, use opaque asset IDs, and check paths and symlinks |
| Malicious media or fonts | Keep parsers updated and limit subprocess runtime and resources |
| Injection through text or media filters | Render text safely and pass subprocess arguments as an array |
| Oversized files or low disk space | Stream uploads with size limits, check space before processing, and require explicit cleanup |
| Unauthorized network access | Require authorized sources, allowlist providers, and validate redirects and destination addresses |

M0 uses synthetic media and a local preview. The replay feasibility assessment records the access evidence available. Each milestone's evidence document lists the runtime controls that were exercised.

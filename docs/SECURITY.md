# Security boundary

The tool hook is cooperative. A customer flow can call a tool outside middleware. The Saphan jail, network door and model proxy must carry the enforced boundary.

The tool gate denies explicitly refused actions and fails closed when it is missing, late or unreadable. The framework-specific input-aware arm exists only in engine builds that support it.

The client requests `--vendor framework`; an older engine refuses it. Where supported, the arm judges declared path keys and commands through the shared Cursor-derived logic. It cannot intercept direct tool calls outside the middleware; paths remain bounded by the jail.

The emitter replaces exact configured secret values in every event field, including nested decision fields. It does not detect encoded, transformed or unconfigured values. Callers must still keep secret values out of order files, manifests, argv and logs; a full planted-secret audit has not run.

The hook and CLI helpers bound captured stdout and discard stderr. The hook client also bounds encoded input before spawning its child, with a configurable byte ceiling. These limits do not prove a live engine boundary. The CLI's local/thin mode is a caller declaration, not transport attestation.

The hook subprocess uses the declared absolute workdir. A relative shell redirection must be judged there, not against the caller's process directory. The Python emitter's child mode refuses lifecycle and outcome fields, but the engine remains responsible for validating the same boundary. Treating an unreadable order at the engine run door as a refusal is the engine's responsibility; this library does not provide it.

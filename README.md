# Athena signed controller releases

Dedicated release publication for Project Athena. Only controller packages
are published here, not VASSAL game assets, saved games or credentials.

The release workflow reads `release-request.json` on the main branch and
builds `update.zip` from declared payload files. It verifies the exact
allowlisted controller paths, expected hashes, payload digests, and Python
syntax/JAR structure; it does not execute the payload. Athena independently
verifies the signature against its locally enrolled public key and verifies
the currently installed file hashes before replacing anything.

The private signing key is stored as the repository Actions secret
`ATHENA_RELEASE_SIGNING_KEY`, never in Git or in a release artifact.
Repository write/workflow permissions are security-sensitive: authorized
writers can cause signed controller code to be released. Do not add
untrusted collaborators, accept unreviewed workflow changes, or expose
secrets in logs. The fixed client URL is
https://raw.githubusercontent.com/VecnaEnterprises/athena-releases/main/update.zip

The initial payload is an inert transport test only. It must be rolled
back after Athena verifies the installed file. It does not play a game.

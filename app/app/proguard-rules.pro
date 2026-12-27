# R8 rules for HermesLink (release shrinking, enabled 2026-10-23).
#
# Libraries ship their own consumer rules (Room, Compose, OkHttp, Tink, Conscrypt);
# everything the manifest references is kept by AGP. This file only carries what the
# app itself needs beyond that — add rules here, never -dontobfuscate wholesale.
#
# Smoke gate before publishing an R8 build: gw/tests/device_typewriter.py 7/7 on the
# emulator (exercises deep-link open, stream render, Room cold start, composer).

# net.i2p.crypto.eddsa (Tink transitive) references JDK-internal sun.security classes
# that do not exist on Android; the code paths using them are never taken on device.
-dontwarn sun.security.x509.**
-dontwarn sun.security.util.**
-dontwarn sun.security.provider.**


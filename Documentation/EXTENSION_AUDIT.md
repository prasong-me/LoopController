# LoopController Network Extension Audit

Audit date: 2026-12-15  
Repository: https://github.com/prasong-me/LoopController  
Branch inspected: `main`  
Tree SHA inspected: `0dea4b2b28b8d4351ddd380aaed8ae3b4ee1fe69`  
Scope: every tracked path in the repository tree, with line-by-line review of the Packet Tunnel provider and its directly connected app-side controller, model, and UI.  
Change policy: this audit adds documentation only. No application source files, project settings, or existing documentation were modified.

## 1. Executive result

**Status: BLOCKED for a buildable and verifiable Apple Network Extension; OBSERVED source-level defects and implementation gaps are documented below.**

The repository contains one Packet Tunnel provider source file, but the tracked tree does not contain an Xcode project/workspace, Packet Tunnel extension `Info.plist`, Network Extension entitlement files, an app-extension embed/build configuration, or an automated test target. Therefore, the extension target cannot be confirmed as a correctly registered, signed, embedded, or buildable iOS app extension from this repository snapshot.

The provider code configures virtual IPv4/DNS settings, then reads packets from the TUN interface and discards them. It does not implement packet forwarding, a tunnel transport, or packet reinjection. The existing `Documentation/LIMITATIONS.md` already acknowledges that forwarding/NAT and related features are incomplete. This audit treats that as a known release blocker rather than misrepresenting it as a newly discovered implementation promise.

## 2. Repository structure observed

The recursive Git tree returned 34 entries and `truncated=false`.

Relevant tracked files:
- `LoopControllerPacketTunnel/PacketTunnelProvider.swift` — the only file under the Packet Tunnel provider folder.
- `LoopController/Controller/VPNManager.swift` — app-side Network Extension configuration and lifecycle manager.
- `LoopController/Models/NetworkProfile.swift` — data model passed to the extension.
- `LoopController/Controller/LoopController.swift` — profile selection and app orchestration.
- `LoopController/Views/ContentView.swift` — Start/Stop UI.
- `Documentation/ARCHITECTURE.md`, `Documentation/LIMITATIONS.md`, and `Documentation/ROADMAP.md` — project intent and declared limitations.

Not present in the tracked tree:
- `*.xcodeproj/project.pbxproj`
- `*.xcworkspace`
- Packet Tunnel extension `Info.plist`
- App and extension `*.entitlements`
- An extension target's build settings and Embed App Extensions phase
- A shared framework/package or other explicit shared-source target for `NetworkProfile`
- Automated test files or a test target
- CI workflow files for building/testing the iOS extension

Absence from this repository tree is observed. It does not prove that no separate, untracked/local Xcode project exists elsewhere.

## 3. Findings and severity

### EXT-001 — Packet Tunnel extension target/configuration is absent from the repository
**Severity: BLOCKER**

Evidence:
- Full recursive repository tree contains no Xcode project/workspace, extension Info.plist, entitlements, or extension embedding/build-phase configuration.
- `LoopControllerPacketTunnel/PacketTunnelProvider.swift` exists as a source file only.
- `Documentation/ARCHITECTURE.md` describes the Packet Tunnel as an execution target, but the tracked repository does not include the project metadata needed to verify target registration.

Why it matters:
Apple requires a Packet Tunnel Provider app-extension target, the packet-tunnel extension point identifier, a principal class entry, and the Network Extension entitlement. The containing app must embed the extension. A Swift subclass by itself is not a registered iOS extension.

Recommended correction:
1. Add or restore the authoritative Xcode project/workspace.
2. Create/verify a Packet Tunnel app-extension target with bundle identifier matching the app-side configuration.
3. Set `NSExtensionPointIdentifier` to `com.apple.networkextension.packet-tunnel`.
4. Set `NSExtensionPrincipalClass` to the provider class using the correct module-qualified value for the target.
5. Enable `com.apple.developer.networking.networkextension` with the Packet Tunnel capability for the required App ID and signing profile.
6. Embed the extension in the containing app.
7. Verify target membership, deployment target, signing, and archive contents.

### EXT-002 — Packet flow reads and drops every packet
**Severity: CRITICAL for any claim of usable VPN/network forwarding**

Evidence: `LoopControllerPacketTunnel/PacketTunnelProvider.swift:63-66`

The callback ignores both arrays returned by `packetFlow.readPackets` and immediately schedules another read. No packet is encapsulated and sent to a peer, processed by a forwarding engine, or written back through `packetFlow.writePackets`.

Impact:
- Traffic routed into the virtual interface is consumed by the provider and not forwarded.
- A configured included route or full-tunnel route can therefore black-hole traffic.
- The current provider is a settings/lifecycle scaffold, not a functioning VPN data plane.

Recommended correction:
1. Select and implement an explicit packet data-plane design (for example, a real tunnel transport or an embedded packet engine).
2. Preserve packet bytes and their protocol numbers.
3. Implement outbound packet handling and inbound packet reinjection with `writePackets` where required by the chosen architecture.
4. Add backpressure, cancellation, error reporting, and bounded buffering.
5. Do not enable routes that direct user traffic into the provider until the data plane is operational and tested.

### EXT-003 — Existing VPN manager selection is not scoped to this extension
**Severity: HIGH**

Evidence: `LoopController/Controller/VPNManager.swift:39-46`

`loadOrCreateManager()` returns `managers.first` without checking whether the manager's `NETunnelProviderProtocol.providerBundleIdentifier` matches `packetTunnelBundleIdentifier`.

Impact:
If more than one configuration created by the app exists, the first returned entry may belong to another tunnel configuration. The next `start(profile:)` call can overwrite its protocol configuration and description.

Recommended correction:
- Filter loaded managers to the expected `NETunnelProviderProtocol` and exact provider bundle identifier.
- Reuse only the matching manager.
- Create a new manager only if no matching entry exists.
- Keep unrelated configurations untouched and test with multiple saved VPN configurations.

### EXT-004 — Extension bundle identifier is a hard-coded placeholder
**Severity: HIGH / BUILD-INTEGRATION BLOCKER**

Evidence: `LoopController/Controller/VPNManager.swift:10-11`

The source comment explicitly says to replace the identifier with the actual Packet Tunnel extension bundle identifier in Xcode. The tracked repository does not contain the Xcode project or target settings needed to verify the value.

Recommended correction:
- Define the extension bundle identifier once in the authoritative project/build configuration.
- Ensure `NETunnelProviderProtocol.providerBundleIdentifier` exactly matches the built extension's `PRODUCT_BUNDLE_IDENTIFIER`.
- Add a build-time or integration check that detects mismatch.

### EXT-005 — Tunnel status is only sampled, not observed
**Severity: HIGH (UI correctness and lifecycle)**

Evidence: `LoopController/Controller/VPNManager.swift:7, 30-31, 39-44`

The published status is set from the connection immediately after `startVPNTunnel()` and when loading a manager. There is no observed `NEVPNStatusDidChange` notification subscription or equivalent status stream.

Impact:
The value may remain at `connecting` or become stale when the system later transitions to connected, disconnected, reasserting, or invalid.

Recommended correction:
- Observe the connection's status-change notification for the selected manager.
- Update the published status on the main actor.
- Rebind the observer whenever the manager is loaded/replaced and remove it when no longer needed.
- Test start, connect, disconnect, failure, app relaunch, and system-initiated stop.

### EXT-006 — Stop does nothing after app relaunch until a manager is loaded
**Severity: MEDIUM**

Evidence: `LoopController/Controller/VPNManager.swift:34-37, 39-46`

`stop()` only calls `stopVPNTunnel()` on the in-memory optional manager. A fresh app process has `manager == nil`; this method then silently reports disconnected without loading the saved matching configuration.

Recommended correction:
- Load the matching saved manager before stopping if the in-memory reference is absent.
- Report a real error when loading or stopping fails.
- Verify behavior after force-quit/relaunch while the tunnel is active.

### EXT-007 — Start/Stop errors are silently swallowed by the UI
**Severity: MEDIUM**

Evidence: `LoopController/Views/ContentView.swift:33-42`

Both button tasks use `try? await`, discarding all errors. The operator receives no visible explanation if saving preferences, starting the tunnel, or stopping it fails.

Recommended correction:
- Add an observable error/result state to the controller.
- Present a user-readable error and retain diagnostic context without exposing secrets.
- Disable or label controls while an operation is in progress.
- Avoid reporting success until the system status confirms the expected state.

### EXT-008 — Profile data is decoded but not semantically validated
**Severity: HIGH**

Evidence: `LoopControllerPacketTunnel/PacketTunnelProvider.swift:8-14, 24-29, 76-81`; model fields in `LoopController/Models/NetworkProfile.swift:17-21, 32-35, 37-45`.

JSON decoding checks structural/type validity only. The provider does not validate route address family, address syntax, prefix range, DNS server syntax, MTU policy, or consistency of profile flags before applying network settings. Prefix lengths are silently clamped to 0...32.

Impact:
Invalid or unsupported profile values can be silently changed or cause `setTunnelNetworkSettings` to fail with limited diagnostic context.

Recommended correction:
- Add a dedicated profile validator before creating network settings.
- Validate IPv4 destinations and prefix lengths in 0...32 for the current IPv4-only implementation.
- Reject IPv6 routes until IPv6 settings and packet handling exist.
- Validate DNS addresses and MTU bounds explicitly.
- Return structured validation errors; do not silently clamp invalid policy values.

### EXT-009 — Full-tunnel mode installs only an IPv4 default route
**Severity: HIGH for privacy/security expectations**

Evidence: `LoopControllerPacketTunnel/PacketTunnelProvider.swift:19-41`

The provider configures `NEIPv4Settings` and optionally appends `0.0.0.0/0`. There is no IPv6 settings or IPv6 default route.

Impact:
On an IPv6-capable network, IPv6 traffic may not be routed through this IPv4-only tunnel. A profile labelled full tunnel must not be presented as preventing all traffic outside the tunnel.

Recommended correction:
- Implement and test IPv6 address, route, DNS, and packet handling as a complete capability; or
- Explicitly declare IPv6 unsupported and prevent/flag full-tunnel mode when IPv6 leakage cannot be ruled out.
- Add dual-stack leak tests on Wi-Fi and cellular networks.

### EXT-010 — DNS search domains are modeled but not applied
**Severity: MEDIUM**

Evidence: `LoopController/Models/NetworkProfile.swift:17-21`; provider `PacketTunnelProvider.swift:43-45`.

The model carries `searchDomains`, but the provider only sets `NEDNSSettings(servers:)`.

Recommended correction:
- Apply validated search domains to the DNS settings when the intended semantics require them; or
- Explicitly mark the field unsupported by the native target and emit a diagnostic instead of silently dropping it.

### EXT-011 — Loopback and blocking policy fields are not implemented in the provider
**Severity: HIGH as a feature-contract gap**

Evidence:
- Model fields: `NetworkProfile.swift:11-15` and `23-30`.
- Provider consumes DNS, routes, fullTunnel and MTU, but never reads `profile.loopback` or `profile.blocking`.

Impact:
The profile model contains loopback and blocking intent that has no native Packet Tunnel implementation. Users or downstream code could mistake stored intent for enforced behavior.

Recommended correction:
- Keep these capabilities explicitly unsupported in the native provider until implemented.
- Add per-capability diagnostics and UI status.
- Do not mark loopback or blocking as active merely because the profile contains enabled flags.
- Add tests proving that unsupported flags fail closed or are reported.

### EXT-012 — Extension target source-sharing for NetworkProfile is unverified
**Severity: HIGH / BUILD RISK**

Evidence:
- `NetworkProfile` is located at `LoopController/Models/NetworkProfile.swift`.
- The Packet Tunnel provider decodes `NetworkProfile.self` at `PacketTunnelProvider.swift:9-10`.
- No Xcode project or shared module/package is present in the tracked tree.

Impact:
App and extension are separate build targets. The provider can only compile against `NetworkProfile` if the source is included in the extension target or provided by a shared module/framework. The repository does not provide evidence of either arrangement.

Recommended correction:
- Put the wire-format model in a small shared source package/framework, or explicitly include the model source in both targets.
- Keep the model independent of app-only frameworks.
- Add a compile test for both app and extension targets.

### EXT-013 — Tunnel endpoint and virtual interface addresses need an explicit design contract
**Severity: MEDIUM / NEEDS VALIDATION**

Evidence: `PacketTunnelProvider.swift:16-21`

The same literal address `10.7.0.2` is used as `tunnelRemoteAddress` and the virtual IPv4 interface address. The code does not document the address allocation model, peer semantics, or collision handling.

Recommended correction:
- Document the chosen virtual interface and peer address semantics.
- Ensure the remote address and local virtual interface address follow Apple's Packet Tunnel configuration expectations and do not collide with reachable networks.
- Test on real devices and representative Wi-Fi/cellular networks before treating this as valid.

### EXT-014 — No automated extension validation or build evidence
**Severity: HIGH / RELEASE GATE**

Evidence: the complete 34-entry repository tree contains no test source files, test target, or CI workflow. The repository README describes requirements and the placeholder bundle identifier, but no build/test result is present in the inspected repository snapshot.

Recommended correction:
- Add tests for profile validation, route conversion, DNS settings, manager selection, and status transitions.
- Add an Xcode build/archive gate for both app and extension.
- Add signing/entitlement checks and inspect the archived .appex metadata.
- Run physical-device tests for start/stop, packet flow, IPv4/IPv6, DNS, sleep/wake, network switching, and failure recovery.

## 4. Line-by-line review summary

### `LoopControllerPacketTunnel/PacketTunnelProvider.swift` — 88 lines
- Lines 1-7: imports and provider entry point; target registration cannot be verified without project metadata.
- Lines 8-14: malformed/missing JSON is rejected, but semantic profile validation is absent.
- Lines 16-22: static tunnel and IPv4 addresses; address contract needs validation.
- Lines 24-29: routes are unconditionally mapped to IPv4; no address-family validation.
- Lines 31-41: full-tunnel only creates an IPv4 default route.
- Lines 43-45: DNS servers are applied; search domains are ignored.
- Lines 47-61: network settings are applied and errors are passed back; no additional diagnostics/recovery.
- Lines 63-67: packets are read and discarded; this is the primary data-plane blocker.
- Lines 69-74: stop callback completes without explicit read-loop cancellation/cleanup.
- Lines 76-82: prefix is silently clamped instead of rejected with a validation error.
- Lines 85-87: private invalid-profile error is minimal and has no localized/structured diagnostic.

### `LoopController/Controller/VPNManager.swift` — 49 lines
- Lines 1-8: imports and observable state; status is not continuously observed.
- Lines 10-11: hard-coded bundle identifier is explicitly a placeholder.
- Lines 13-32: configuration is saved/reloaded and tunnel start is requested; status is sampled too early to be authoritative.
- Lines 34-37: stop depends on an in-memory manager and has no surfaced failure state.
- Lines 39-47: first saved manager is selected without provider-identifier filtering.

### `LoopController/Models/NetworkProfile.swift` — 113 lines
- Lines 1-9: model and profile kinds; no versioned schema/migration marker.
- Lines 11-15: loopback fields are present but not consumed by the provider.
- Lines 17-21: DNS search domains are present but not applied.
- Lines 23-30: blocking policy is represented but not enforced by the provider.
- Lines 32-35: route model has no explicit address-family discriminator or validation.
- Lines 37-67: model fields/init; no semantic validation boundary.
- Lines 69-112: built-in profiles include features that the current provider does not implement; this must remain visibly unsupported rather than implying enforcement.

### `LoopController/Views/ContentView.swift` — 50 lines
- Lines 1-30: profile selection UI; it displays intent but no target capability diagnostics.
- Lines 32-44: Start/Stop errors are swallowed; no loading state or status display.
- Lines 45-49: basic navigation only; no extension status/error surface.

### `LoopController/Controller/LoopController.swift` — 29 lines
Reviewed in full. It is a thin profile selector/delegator. It has no explicit validation, error presentation, or lifecycle observer; those responsibilities should be assigned deliberately rather than duplicated across layers.

### Other folders
- `LoopController/Exporters/*`: these are configuration exporters, not part of the Packet Tunnel extension target. They were checked for scope boundaries; they must not be treated as proof that the native provider implements equivalent network behavior.
- `Config/Profiles/*`: profile data is configuration input, not extension implementation.
- `Documentation/*`: the existing limitations document correctly warns that forwarding/NAT, DNS interception, blocklist enforcement, full-tunnel production behavior, IPv6 and SideStore compatibility are not complete. The audit adds detail and does not silently change those declared limits.
- No further tracked extension implementation folders are present in the inspected tree.

## 5. Recommended remediation order

1. **P0 — Restore buildable extension structure:** Xcode project, Packet Tunnel target, Info.plist, entitlement, signing and embedding.
2. **P0 — Prevent traffic black-holing:** do not enable included/full-tunnel routes until packet handling is implemented and verified.
3. **P1 — Fix manager selection:** match exact provider bundle identifier; never overwrite another saved VPN configuration.
4. **P1 — Replace placeholder bundle ID:** source it from the real extension target setting and validate it.
5. **P1 — Add profile validation:** reject invalid route/DNS/MTU/address-family inputs.
6. **P1 — Make feature support explicit:** IPv6, loopback, blocking and DNS search domains must be implemented or reported unsupported.
7. **P1 — Add lifecycle correctness:** observe status changes, load manager before stop, cancel packet reads, and surface errors.
8. **P2 — Add automated and device tests:** build/archive, entitlements, app-extension embedding, packet flow, DNS, dual-stack, lifecycle and failure recovery.

## 6. Acceptance checklist

- [ ] Xcode app and Packet Tunnel targets both build.
- [ ] Extension Info.plist contains the correct extension point and principal class.
- [ ] App and extension signing contain the required Network Extension entitlement.
- [ ] Built app embeds the expected `.appex`.
- [ ] Extension bundle identifier matches the identifier configured by VPNManager.
- [ ] Existing VPN configurations are matched by provider identifier and not overwritten accidentally.
- [ ] Invalid profiles fail with clear validation errors.
- [ ] No packet is silently discarded in a mode advertised as functional.
- [ ] Full-tunnel claims are validated for both IPv4 and IPv6 or clearly constrained.
- [ ] DNS search domains and all other modeled features are implemented or explicitly marked unsupported.
- [ ] Status updates are observed and shown in the UI.
- [ ] Stop works after app relaunch.
- [ ] Errors are visible and traceable.
- [ ] Automated build/tests and physical-device tests pass.

## 7. Official Apple references

- NEPacketTunnelProvider — Packet Tunnel provider class, required entitlement, extension target, Info.plist extension point/principal class, and embed phase:
  https://developer.apple.com/documentation/NetworkExtension/NEPacketTunnelProvider
- Packet Tunnel Provider overview:
  https://developer.apple.com/documentation/NetworkExtension/packet-tunnel-provider
- NEPacketTunnelFlow — packet read/write API:
  https://developer.apple.com/documentation/NetworkExtension/NEPacketTunnelFlow
- readPackets(completionHandler:) — one callback per read and caller schedules subsequent reads:
  https://developer.apple.com/documentation/NetworkExtension/NEPacketTunnelFlow/readPackets(completionHandler:)
- writePackets(_:withProtocols:) — packet reinjection API:
  https://developer.apple.com/documentation/NetworkExtension/NEPacketTunnelFlow/writePackets(_:withProtocols:)
- NETunnelProviderManager — manager and entitlement requirements:
  https://developer.apple.com/documentation/NetworkExtension/NETunnelProviderManager
- loadAllFromPreferences() — returns saved VPN configurations created by the calling app:
  https://developer.apple.com/documentation/NetworkExtension/NETunnelProviderManager/loadAllFromPreferences(completionHandler:)
- NETunnelProviderProtocol.providerBundleIdentifier — selects the specific tunnel provider extension:
  https://developer.apple.com/documentation/NetworkExtension/NETunnelProviderProtocol/providerBundleIdentifier

## 8. Evidence boundaries

Observed:
- The GitHub main-branch tree has 34 entries and is not truncated.
- The Packet Tunnel folder contains one Swift source file.
- The provider reads packets but ignores packet/protocol arrays and does not write packets back.
- The app manager chooses the first saved manager without checking provider bundle identifier.
- The extension bundle identifier is documented in source as a placeholder.
- The model includes loopback, blocking and DNS search-domain fields not consumed by the provider.
- The UI suppresses Start/Stop errors using `try?`.
- The repository tree does not contain the Xcode project, extension Info.plist, entitlement files, test target or CI workflow.

Not verified:
- Whether a separate local Xcode project exists outside this repository.
- Whether the code currently compiles in a local Xcode environment.
- Whether Apple signing, provisioning and entitlement approval are configured outside the repository.
- Whether the extension has been installed or run on a physical device.
- Actual packet, DNS, route, IPv6, sleep/wake or network-switch behavior on hardware.

No source code was changed by this audit. This document is an evidence-backed review and remediation plan, not a claim that fixes have been applied.

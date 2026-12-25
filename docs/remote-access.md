# Control your Mac from your Windows PC (private SSH tunnel)

Ribbon Runtime Studio runs on your Mac and renders the same no-chat dashboard on your Windows PC. The Windows viewer does not run the model, maintain a copy of its settings, or expose a new HTTP server. It opens the Mac's existing dashboard through an SSH local forward, so all models/configuration/start/stop actions still happen on the Mac.

**No LAN/public dashboard bind, router port forward, web proxy, or shared password is needed.** The dashboard and each native inference server stay on Mac loopback. SSH is optional for remote dashboard control. For inference clients on a trusted LAN, use the separate authenticated inference-only bridge from the runtime Endpoint settings (see README), never the individual native engine APIs. MLX-LM has no native API authentication, and vLLM authentication covers only selected native routes.

## Optional SSH setup during installation

The full interactive AI Lab installer asks whether to enable macOS Remote Login for your **current local Mac account**. The default is No. With the new Mac in front of you:

```sh
./install.sh --enable-remote-login  # explicit opt-in after native installation
# or
./install.sh --no-remote-login      # explicitly skip the SSH offer
```

Choosing Yes enables only this optional system feature. Noninteractive setup skips SSH unless you pass `--enable-remote-login` explicitly. A local native administrator authorization prompt may still appear; the script never accepts or records your password. It does not run the entire installer as root.

If AI Lab is already installed, use:

```sh
./lab remote-login status         # read-only; may report unavailable without cached admin authorization
./lab remote-login enable         # default-No confirmation at the local console
./lab remote-login enable --yes   # explicit consent, also usable with pre-authorized sudo
```

The setup checks the current local console account, effective SSH PAM configuration and directory service access groups. If Remote Login is off and there is no existing conflicting policy, it can create a new restricted SSH service access group and add only that account (or reuse an already verified single-account group), **then** use Apple's supported `systemsetup` switch. It verifies the access list and service state again after activation. Already-enabled, shared, disabled/ambiguous access policies or preexisting empty groups are never overwritten. If authorization, the native CLI (including privacy restrictions), or the directory checks fail, the installer stops the SSH step and prints the official manual fallback below. It attempts to revert only an activation it itself made from a confirmed Off state when the post-check fails. A newly created restricted group can remain for manual setup; existing users/groups are never deleted. There is no SIP, Full Disk Access, sshd configuration, firewall or router bypass. Full installation can continue even if the optional Remote Login step needs your manual attention.

The automatic SACL sequence has been tested using mocks, not on this future Mac. On a new Mac with ungenerated host keys or an OS-managed access list, the manual Apple Sharing step may still be required.

## Once: pair your Mac and your Windows PC

1. On the Mac, finish installing AI Lab and run `./lab start` from its checkout. Open `http://127.0.0.1:8787` on the Mac to verify Studio opens.
2. If the optional installer step did not already verify Remote Login, open macOS **System Settings → General → Sharing → Remote Login**. Turn it on locally and choose **Only these users**, selecting your intended Mac account while preserving any other existing users you still rely on. Do not turn on full disk access for remote users for this workflow. The script never changes sshd configuration or broader account permissions. Use the Mac's own LAN address, or its authenticated private tailnet address if you already use that connection, not the NAS model-storage address. Avoid public SSH port forwarding.
3. On the Mac itself, display the Ed25519 host-key fingerprint:
   ```sh
   ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   ```
   Keep the displayed SHA256 fingerprint available. If this file is not readable or not present, use the host keys shown by the Mac's administrator/Remote Login setup. Do not accept a fingerprint received from an unverified network peer.
4. In Ribbon Control Center → Home → Ribbon AI Lab, enter that Mac hostname/address, Mac account short name and optional SSH port, then select Connect via SSH. The viewer keeps non-secret connection settings and verified host keys under `%LOCALAPPDATA%\Ribbon\AI Lab Remote`; the OpenSSH console handles any authentication prompt. The viewer does not save your password. Use your normal OpenSSH key authentication; keep the private key on your Windows PC, preferably passphrase-protected. During first pairing compare the prompt against the fingerprint you checked **on the Mac itself**. Do not trust an unknown/changed host key automatically. A new host key after reinstall requires a new verification.
5. Connect and open the panel. The local endpoint is always `http://127.0.0.1:8787` on your Windows PC, carried through SSH to the Mac's `127.0.0.1:8787`. User authentication is provided by SSH; Studio's exact loopback Host/Origin and CSRF token checks are unchanged.

The PC must have OpenSSH Client available. It can be enabled in Windows Optional Features if missing. The Mac needs to remain awake and Studio started. Closing the viewer/tunnel disconnects remote access, but does not unload any actively serving Mac model unless you select **Stop server**, nor stop unrelated processes.

## Manual connection (without the Windows viewer)

From PowerShell on your Windows PC, after you have verified the Mac's host key in your OpenSSH known_hosts and authorized your key on the Mac, run this using your real Mac username/address:

```powershell
ssh -N -T -L 127.0.0.1:8787:127.0.0.1:8787 -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ForwardX11=no -o ServerAliveInterval=15 -o ServerAliveCountMax=3 macuser@mac-address
```

Leave the SSH process open, then open `http://127.0.0.1:8787` on your Windows PC. The first port must be 8787 because the dashboard validates the exact Host/Origin port. If this address is occupied on your Windows PC, close the conflicting app yourself or use the Mac browser. The viewer must not terminate an unrelated process or silently attach to it. Ctrl+C in this PowerShell window closes your manual tunnel.

For new SSH key setup, Microsoft's OpenSSH documentation explains key generation. Copy **only the public key** to the selected Mac account using your already verified SSH connection or a local Mac Terminal. For stronger least-privilege, a dedicated authorized key can be restricted to this forward using OpenSSH's `restrict,port-forwarding,permitopen="127.0.0.1:8787",command="/usr/bin/false"` key options. Do not replace your existing `authorized_keys` file; add a new entry only if you understand its scope. Retain key and known_hosts files privately on your own PC. Remove that entry or disable Remote Login when you no longer want remote access.

## Disable or review Remote Login

Remote Login and the SSH service ACL live outside your AI Lab folder. Removing or retiring that folder will **not** change these OS settings. When you no longer need your Windows PC remote control, disconnect the viewer and go to **System Settings → General → Sharing → Remote Login** on the Mac itself. If this was enabled solely for AI Lab, switch it Off (or use the Apple-supported `sudo systemsetup -setremotelogin off` locally). Never disable an existing SSH service you rely on from a remote session, and do not remove other users, groups or keys. If setup created a restricted entry you no longer need, review it in Sharing; don't delete unknown directory records. Your Windows pairing key can be removed separately if it was dedicated to this viewer.

## What was verified

A real OpenSSH client forwarded the local dashboard through a disposable SSH test server in the Linux QA environment, using ephemeral Ed25519 keys and pinned host-key verification. The two loopback interfaces simulated separate machines and used the same forwarded port. Status access and a valid CSRF-protected settings mutation succeeded; foreign hosts/origins, wrong ports, cross-site requests and missing tokens were rejected. Mocked setup tests cover affirmative/negative install choices, fresh restricted-group-before-enable ordering, existing configurations, missing authorization, unreadable/customized policy, failed member additions, privacy-blocked activation, and post-activation rollback. The Mac itself, its actual Remote Login/ACL settings, and your Windows PC's real SSH key pair have not been exercised yet.

Official references: [Apple Remote Login](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac) · [Apple systemsetup](https://support.apple.com/guide/remote-desktop/apd95406b8d/mac) · [Apple SSH PAM configuration](https://github.com/apple-oss-distributions/OpenSSH/blob/main/pam.d/sshd) · [Apple SACL enforcement implementation](https://github.com/apple-oss-distributions/pam_modules/blob/main/modules/pam_sacl/pam_sacl.c) · [Windows OpenSSH key management](https://learn.microsoft.com/en-us/windows-server/administration/OpenSSH/openssh_keymanagement) · [OpenSSH client options](https://man.openbsd.org/ssh_config) · [OpenSSH authorized keys](https://man.openbsd.org/sshd.8)

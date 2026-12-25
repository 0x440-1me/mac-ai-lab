# Control your Mac from Windows PC (private SSH tunnel)

Ribbon Runtime Studio runs on your Mac and renders the same no-chat dashboard on Windows PC. The Windows viewer does not run the model, maintain a copy of its settings, or expose a new HTTP server. It opens the Mac's existing dashboard through an SSH local forward, so all models/configuration/start/stop actions still happen on the Mac.

**No LAN/public dashboard bind, router port forward, web proxy, or shared password is needed.** The dashboard and each inference server stay on Mac loopback. SSH is the only remote connection. Do not expose the individual engine APIs: MLX-LM has no native API authentication and upstream can accept per-request model choices; vLLM authentication covers only selected native routes. Keep those endpoints for trusted local clients on the Mac.

## Once: pair your Mac and Windows PC

1. On the Mac, finish installing AI Lab and run `./lab start` from its checkout. Open `http://127.0.0.1:8787` on the Mac to verify Studio opens.
2. In macOS **System Settings → General → Sharing → Remote Login**, turn on Remote Login **yourself**. Choose only the Mac account you intend to use. Do not turn on full disk access for remote users for this workflow. The installer never changes Sharing, SSH configuration, or your account permissions. Use the Mac's own LAN address, or its authenticated private tailnet address if you already use that connection, not the NAS model-storage address. Avoid public SSH port forwarding.
3. On the Mac itself, display the Ed25519 host-key fingerprint:
   ```sh
   ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   ```
   Keep the displayed SHA256 fingerprint available. If this file is not readable or not present, use the host keys shown by the Mac's administrator/Remote Login setup. Do not accept a fingerprint received from an unverified network peer.
4. In Ribbon Control Center → Home → Ribbon AI Lab, enter that Mac hostname/address, Mac account short name and optional SSH port, then select Connect via SSH. The viewer keeps non-secret connection settings and verified host keys under `%LOCALAPPDATA%\Ribbon\AI Lab Remote`; the OpenSSH console handles any authentication prompt. The viewer does not save your password. Use your normal OpenSSH key authentication; keep the private key on Windows PC, preferably passphrase-protected. During first pairing compare the prompt against the fingerprint you checked **on the Mac itself**. Do not trust an unknown/changed host key automatically. A new host key after reinstall requires a new verification.
5. Connect and open the panel. The local endpoint is always `http://127.0.0.1:8787` on Windows PC, carried through SSH to the Mac's `127.0.0.1:8787`. User authentication is provided by SSH; Studio's exact loopback Host/Origin and CSRF token checks are unchanged.

The PC must have OpenSSH Client available. It can be enabled in Windows Optional Features if missing. The Mac needs to remain awake and Studio started. Closing the viewer/tunnel disconnects remote access, but does not unload any actively serving Mac model unless you select **Stop server**, nor stop unrelated processes.

## Manual connection (without the Windows viewer)

From Windows PC PowerShell, after you have verified the Mac's host key in your OpenSSH known_hosts and authorized your key on the Mac, run this using your real Mac username/address:

```powershell
ssh -N -T -L 127.0.0.1:8787:127.0.0.1:8787 -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ForwardX11=no -o ServerAliveInterval=15 -o ServerAliveCountMax=3 macuser@mac-address
```

Leave the SSH process open, then open `http://127.0.0.1:8787` on Windows PC. The first port must be 8787 because the dashboard validates the exact Host/Origin port. If this address is occupied on Windows PC, close the conflicting app yourself or use the Mac browser. The viewer must not terminate an unrelated process or silently attach to it. Ctrl+C in this PowerShell window closes your manual tunnel.

For new SSH key setup, Microsoft's OpenSSH documentation explains key generation. Copy **only the public key** to the selected Mac account using your already verified SSH connection or a local Mac Terminal. For stronger least-privilege, a dedicated authorized key can be restricted to this forward using OpenSSH's `restrict,port-forwarding,permitopen="127.0.0.1:8787",command="/usr/bin/false"` key options. Do not replace your existing `authorized_keys` file; add a new entry only if you understand its scope. Retain key and known_hosts files privately on your own PC. Remove that entry or disable Remote Login when you no longer want remote access.

## What was verified

A real OpenSSH client forwarded the local dashboard through a disposable SSH test server in the Linux QA environment, using ephemeral Ed25519 keys and pinned host-key verification. The two loopback interfaces simulated separate machines and used the same forwarded port. Status access and a valid CSRF-protected settings mutation succeeded; foreign hosts/origins, wrong ports, cross-site requests and missing tokens were rejected. The Mac itself, its Remote Login settings, and Windows PC's actual SSH key pair have not been exercised yet.

Official references: [Apple Remote Login](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac) · [Windows OpenSSH key management](https://learn.microsoft.com/en-us/windows-server/administration/OpenSSH/openssh_keymanagement) · [OpenSSH client options](https://man.openbsd.org/ssh_config) · [OpenSSH authorized keys](https://man.openbsd.org/sshd.8)

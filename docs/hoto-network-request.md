# Request to the network team: HOTO public address

> **Item 1 is WITHDRAWN. Do not act on it.**
>
> The public IP 117.240.74.195 carries nine public sites, not only HOTO. Forwarding it to 8443 would take the other eight off the internet.
>
> The plan instead (IT, 10 Dec 2026) keeps 443 everywhere. The web server gets a second internal IP that serves only the public sites, and the forward points to that IP. That plan is being written up separately.
>
> Items 2 and 3 below still stand.

**Subject:** ~~Change the port forward for mineapp.balasorealloys.in (117.240.74.195): 443 to 8443~~ (withdrawn)

Dear Network Team,

Thank you for setting up the public address for the HOTO tablet app (mineapp.balasorealloys.in, 117.240.74.195). We need one change to it before the VAPT, and two smaller ones.

## 1. ~~Forward the public IP to port 8443, not 443~~ (WITHDRAWN, see the note at the top)

**Today:** 117.240.74.195, TCP 443, is forwarded to 192.168.10.29, TCP 443.

**Problem:** 192.168.10.29 hosts about 28 internal sites on port 443 and picks one by the name requested. Through the public IP, every one of them can be reached from outside by asking for its name. On 10 December we confirmed that asking 117.240.74.195 for mines.balasorealloys.in returns the internal Mines dashboard and its API. The bare IP returns the HR Management System. Only the HOTO tablet API was meant to be public.

**Change requested:**

| | From | To |
|---|---|---|
| Public 117.240.74.195, TCP 443 | 192.168.10.29 : **443** | 192.168.10.29 : **8443** |
| Public TCP 80 | (closed) | keep closed |
| Any other port | (none) | none |

On 8443, only the HOTO site answers. Any other name, or the bare IP, has its connection closed. Port 443, which the internal sites use, is not touched.

**Inside the network:** company Wi-Fi resolves mineapp.balasorealloys.in to the public IP, and that works today through hairpin NAT. Please apply the same 8443 forward to inside traffic too.

**Order:**
1. We install the 8443 site on 192.168.10.29 first. It also stays on 443 during the switch, so tablets keep working whichever side moves first.
2. You switch the forward.
3. We test.

If the switch cannot be made soon, please consider pausing the current forward until it can.

**Check after the change, from outside the company network** (for example a phone on mobile data):
- `https://mineapp.balasorealloys.in/` should answer **404**: `{"detail":"Not Found"}`.
- `https://117.240.74.195/` should have its **connection closed**, not show the HR site.
- `curl --resolve mines.balasorealloys.in:443:117.240.74.195 https://mines.balasorealloys.in/` should have its **connection closed**.

## 2. Keep the visitor's real address (please confirm)

The HOTO site limits how often one address may call it, for example how often a device may ask to join. Please confirm whether the forward keeps the visitor's own IP, with no source NAT. If every visitor arrives as the firewall's address, one person could use up the limit for every tablet, and our logs could not tell visitors apart.

## 3. Internal addresses in public DNS (when convenient)

Public DNS currently answers mines.balasorealloys.in with 192.168.10.29, a private address. That publishes the internal layout and the name to ask for. Please move internal-only names to internal DNS (split-horizon) so public DNS no longer answers for them.

## For information

- TLS on the new port allows only TLS 1.2 and 1.3 with forward-secret ciphers.
- The certificate stays the same wildcard (*.balasorealloys.in).
- The certificate file shared by all sites on 192.168.10.29 (`/etc/ssl/certs/fullchain.crt`) includes the self-signed root certificate. Removing it is a small clean-up a scanner will mention. It affects every site on that host, so it is your call.

Regards,
Mines IT

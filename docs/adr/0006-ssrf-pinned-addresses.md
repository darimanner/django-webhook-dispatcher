# ADR-0006: Deliveries pinned to a checked address

- **Date:** 2026-12-22
- **Status:** Accepted

## Context

The worker calls URLs that API users choose, from inside our network, and the attempt log shows them the start of each response. Without a check, an endpoint such as `https://10.0.0.5/` or a name that points to a cloud metadata service turns the dispatcher into a way in. Checking the URL when it is saved is not enough: the owner of a domain decides what it resolves to, and can change the answer between our check and our connection (DNS rebinding).

## Decision

Each attempt validates the URL again, resolves the host once and refuses it if any of its addresses is outside the public internet. An address is public if it is globally routable and not multicast; an IPv6 address must also be inside `2000::/3`, which leaves out the forms that wrap an IPv4 address, such as mapped and NAT64 ones. The request then goes to the checked address itself, IPv4 if there is one, while the `Host` header, SNI and the certificate check keep the original name (SNI and the check without a trailing dot, which certificates do not carry). Redirects are not followed and proxy variables are ignored. Hosts in `WEBHOOKS_TRUSTED_HOSTS` skip the https and address checks and are called by name.

## Consequences

**Positive:**

- There is no second lookup that could give another answer, so DNS rebinding does not work
- Unusual spellings such as `127.1` or `2130706433` need no rules of their own: they are judged by the address they resolve to
- It works the same in every deployment, with no extra infrastructure

**Negative:**

- It protects only requests that go through `send`. An egress firewall covers the whole process, whatever the code does, and is still worth having in production
- It knows only the public address registry. A public address with an internal meaning passes: our own public services, Azure's platform address `168.63.129.16`, or a NAT64 prefix that a network took from its own range. Only a firewall can know those
- One address per attempt: if it does not answer, the others wait for a retry, which may well pick the same one
- A host with one private address among public ones is refused, even if the owner meant no harm
- The errors differ for a name that does not exist and one that is refused, so an API user can find out which internal names exist, though not their addresses
- A trusted host is trusted completely: whoever controls its DNS decides where the request goes

**Neutral:**

- A refused target is a failed attempt and is retried, because DNS mistakes get fixed

## Alternatives Considered

1. **Check the URL only when the endpoint is saved** - simple, and the user sees the error at once, but the DNS answer can change a second later.
2. **Resolve and check, then let httpx connect by name** - rejected: httpx looks the name up again, and that answer is not checked.
3. **An egress proxy or firewall alone** - the stronger boundary, but it lives outside this repository, and a deployment that forgets it would have no protection at all. It complements this check.

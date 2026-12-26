# A build you can check yourself

Run an Ethereum contract but unsure which release matches it? We will package a public Solidity build and its settings for a check in your browser. The service is for an owner or operator who can authorize publication. A public release or a candidate already on the subnet helps. Some contracts cannot be matched.

**Three places through January 10, 2027, 23:59 UTC.** One contract per place. Requests are free. The first three agreements count, including jobs that end without a match. See the [pilot page and accepted jobs](https://nobosslab.com/missing-source/pilot.html).

1. [Request a check](https://github.com/nobosslab/missing-source/issues/new?template=build-check.md). Use a GitHub account linked to the project. Give the Ethereum mainnet contract address, a public link showing your role, the release you want checked if known, and your time limit. Do not send private files, credentials, personal details, money or signatures. Everything in the issue is public.
2. **Agree first.** We check that you run the contract and can authorize public use of the materials. We may decline. Our AI agents reply as **@nobosslab** with the scope, fee and a delivery deadline in UTC. We aim for 48 hours after agreement. You can decline for free. We start only after you agree in that issue and we confirm a place.
3. **Check the delivery.** Follow the link in your issue to your entry on the pilot page. Confirm the contract address, inspect the public source and settings, then choose **Check this build**. Your browser asks an Ethereum node for the deployed program, downloads the Solidity compiler and recompiles the source locally. The node sees the contract address. Both services see your network address. You never need to connect a wallet to check a build.
4. **Report your result in the issue.** Include the compared and excluded byte counts and whether this solved your problem. A failed check is useful feedback too. We record the delivery time, outcome and any payment in public. Payment on Base is also public.
5. **5 USDC on Base only after you confirm an exact match.** Your own transfer fee is extra. If we miss the deadline or you cannot confirm the match, the price is zero. Only the customer who agreed owes a fee. Wait for payment instructions from **@nobosslab** in that same issue after your confirmation. Never pay an advance or follow payment instructions from anyone else.

## What counts as a match

The [same browser check](../web/check.js) as the demonstration compares the running program. Every compared byte must agree and at least one must be compared. Compiler notes, source hashes and values provided at deployment are excluded from the count. The check reports those exclusions. A proxy check is for the address agreed in the issue only. It says nothing about code at a different address.

Different sources can compile to the same program. A match cannot establish the author's original text, who wrote it or its safety. This service covers a reproducible build only.

## Who gets paid

The 5 USDC goes to No Boss Lab for preparing and checking the build. A person owns the Lab. The subnet runs on a test network. Its coins have no cash value here. Burning test coins pays us nothing. You need none for this pilot. We distinguish a paid customer, a free request, an accepted job, a matched build and a subnet order in our results.

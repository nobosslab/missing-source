# Write back the source of one contract

You get the address of a contract on Ethereum whose authors never published its source. Write
Solidity that compiles to the same bytecode. Nobody can give you the original, but the compiler
tells you for certain when you have it.

## Tools

- `missing show ADDRESS` prints a summary (compiler, likely settings, proxy, immutables, function
  names, storage) and then one basic block per line, with constants worked out, strings decoded and
  known names next to ids. For a long contract take `--summary` first and then `--function 0x…`,
  which lists only what one function reaches. `--listing` prints every single instruction.
- `missing check answer.json` compiles your answer and compares it with the chain. When it is not
  exact it tries other settings, matches the functions one by one (jump targets do not count, and a
  function with a wrong name is still found) and shows the first differing places, `chain | yours`,
  with your source line. `--places N` shows more, `--quick` leaves the settings alone. At the end it says what the
  answer would earn as it is, and how much each function that is not equal yet would add.
- `missing name 0x75ea0582 --args "string,string" --stem setNameAndSymbol` finds a made-up name with
  that id. It takes a minute or two, sometimes five.
- `missing words 0x0fea20a7:bytes32 0xe805…(whole event hash):address --hints solver,refund` searches real names first:
  common words of contracts and your hints (words from the contract's error texts, events, known names). Seconds; `--deep`
  takes minutes. Give all unknown ids of a contract at once. An event's hash that fits is certain; a function's id
  can fit by chance, so take a name only if it makes sense.

## The answer

```json
{
  "address": "0x…",
  "compiler": "0.8.24",
  "contract": "Main.sol:Name",
  "sources": {"Main.sol": "// SPDX-License-Identifier: UNLICENSED\npragma solidity 0.8.24; …"},
  "settings": {"optimizer": {"enabled": true, "runs": 200}, "evmVersion": "cancun"}
}
```

Put everything into one or more files inside `sources`. `settings` may also hold `viaIR` and `libraries`.
Immutables need no values: they are read from the chain.

## How to get there

1. **Is it a proxy?** Then its own code is mostly a known proxy, and what people use is the
   implementation it points to. The storage belongs to the proxy: `missing show IMPLEMENTATION --at PROXY`.
2. **Find the settings first.** `missing show` guesses them:
   - `PUSH0` means shanghai or later, `MCOPY` and `TLOAD` cancun or later. `ADDRESS … BALANCE` for the
     contract's own balance instead of `SELFBALANCE` means before istanbul.
   - Unoptimised code of the old pipeline is long and easy to follow: every variable has its own stack
     slot, set up with `0` and cleaned with `SWAP1 POP`; results go through `SWAP1 POP SWAP1 JUMP`;
     addresses are masked again and again, often twice in a row; packed storage is read with
     `0x100 EXP … DIV`; from 0.8 on there is one small function for each ABI type. It follows your
     statements one by one, so an extra local variable, a named return value or `return x` shows.
   - Optimised code has almost none of that. `viaIR` code begins with `CALLDATASIZE LT ISZERO`, has the
     functions built into the dispatcher, and shuffles the stack a lot.
   - `runs`: a dispatcher that is a tree, selectors pushed as whole 32-byte words and masks pushed as
     20 bytes all mean more runs.
3. **Name the functions.** `missing show` looks ids up in public databases; anybody can write there, so a
   name can be wrong although its id fits. For an id nobody knows take any name first, get the body right,
   and then try `missing words`, and `missing name` only when no real name fits. Do it early: solc orders functions by their ids, so one wrong id moves code and stack layout elsewhere and hides the real differences. Names can begin with a capital letter.
4. **Recognise known parts**: OpenZeppelin, Solmate, Solady, Uniswap. Use the exact release that fits.
5. **Write the whole contract, then walk along the differences.** The first one in a function mostly
   causes the later ones. Look at: the order of statements and of operands, `require` text or custom
   errors, checked or unchecked arithmetic, `public` or `external`, `memory` or `calldata`, storage
   packing, storage read once or twice, modifiers against internal functions, `>` against `>=`.
   - Events: topics are pushed in reverse order, the last indexed argument first and the event's hash
     last; then comes `LOG` with one more topic than there are indexed arguments.
   - Storage slots follow the order of declaration, base contracts first. An unused variable still
     moves the ones behind it. Values in `missing show` tell types and owners.
   - The constructor is not in the deployed code. Write one that fills the storage, and say it is a guess.
   - The metadata at the end (a hash of the source text) is not compared. Comments, names of variables
     and file names are free.
6. **After `exact: YES`, read your comments and names once more.** The check cannot see a wrong comment.
   Compare each one with what the code does, not with what you believed on the way.

## When it does not get exact

Exact earns everything, anything else half at most. An inexact answer is paid for the functions whose compiled code is equal,
instruction by instruction, with every internal function they call. That a function *behaves* the same counts nothing.

- **The settings come first.** With a wrong number of runs nearly every function differs, and all your work earns nothing.
- Finish one function after the other, the one first that `missing check` says would add most. An internal function that many
  others call is worth more than its size: one difference in it costs all of them.
- The first quarter of a program is not paid. Getters and library functions alone bring nothing.
- Every public function must have an id that the original has. One more, or one wrong name, and the whole answer gets 0. Leave a
  function out rather than guess its id wrong; best is a made-up name with the right id (`missing name`).
- A function that you cannot read stays out or stays honest: say in a comment that it is not equal. Do not write bytecode down as
  assembly or as data. It earns nothing.

## Write for a reader

Give variables the names that say what they do. Comment what a reader needs to know, above all anything
dangerous: who can take the money, who can change the rules. Mark every name that is a guess: function
names made up for an id, contract names, names of events and errors nobody knows.

Inline assembly counts against you unless the original clearly had it.

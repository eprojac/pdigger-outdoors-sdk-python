# Contributing

1. Change the code and its tests. Plain words in everything a person reads.
2. `make test` must pass: it runs in Docker, without a network, and asks for 100 % coverage.
3. What the SDK writes and sends is one contract for all four languages: [spec/SDK-DESIGN.md](spec/SDK-DESIGN.md). A change
   there begins in the maintainers' shared project (not published), with new golden files, and goes into all four.
4. Public files hold no customer names, no addresses and no accounts.

# What's new in Retro Pocket

Newest first. Each release starts with a heading `## v1.2.3: Title`, then
its changes under `### New`, `### Improved` and `### Fixed` (leave out the
ones a release doesn't have). Changes not released yet go under
`## Unreleased: Title`, which becomes the version's heading when it is
released. The release workflow copies a version's part into its GitHub
release (tools/changelog.py), and Retro Pocket's Patch Notes page shows it,
so write for the people playing: plain words, no file names or programming
terms. A release can't be published without its part here.

## Unreleased: Installers
### New
- Retro Pocket now has an installer for each system: a setup program for Windows, a disk image for Macs and an installer for Linux.

## v1.7.0: Standard encryption for rooms
### Improved
- Online rooms are now encrypted with ChaCha20-Poly1305, the same standard secure websites use, through a widely used and reviewed library, instead of encryption Retro Pocket made itself. Everyone in a room needs this version: rooms on earlier versions can't be joined from this one, and the other way round. Retro Pocket offers the update when the library opens.

## v1.6.0: Rooms that start by themselves
### New
- Online rooms connect by themselves on Nintendo DS, Nintendo 3DS, GameCube and Wii: when the game opens, the host's emulator is already hosting and everyone else's joins it, with nothing to click. If a friend's computer is quicker than the host's, it waits for it. (On Linux, GameCube and Wii games still show what to click.)
- If a friend's internet drops during an online game, they get back into the room by themselves when it's back (for up to three minutes), with their place kept. In NES, SNES and Nintendo 64 games, their game waits meanwhile and then carries on with everyone else's, from where the game is by then. A Game Boy link cable plugs back in.
### Improved
- When an online NES, SNES or Nintendo 64 game slows down because of a slow internet connection, the game window says so, and whose connection it is when it can tell. A computer too slow for the game says so too.
- When someone's line goes quiet in the middle of a game, the others wait for them for 10 seconds at most, then play on, and they read that the player lost the connection rather than that they left.
- When the host closes the room or ends the game, everyone else's game window says that, instead of saying the connection was lost.
- In GameCube and Wii rooms, each player plays as their seat in the room (the host is always player 1), whoever's game connects first, and their name in Dolphin starts with it (P1, P2...).
### Fixed
- On Windows, a friend's game no longer loses its way to the host's when the emulator has to try connecting more than once.
- In 3DS rooms, the emulator's Host and Join windows come with the room's details filled in, as they were meant to.
- On a Mac, each 3DS game keeps its own saves and settings, as on Windows and Linux, and uses the controls Retro Pocket sets up. Saves you already have are copied over the first time each game starts.
- On a Mac, 3DS games start straight away, without first showing a warning that another program started the emulator.
- On a Mac, joining a room on your home network, or letting friends from outside it into yours, waits while the Mac asks whether Retro Pocket may find devices on your network, instead of failing at once. If that's turned off, Retro Pocket says where to turn it on, and the Mac's question now says why it's asked.
- Someone in the host's own home can join with the room's code, even when the home's router doesn't let them back in through its internet address (many don't). Before, they read "Couldn't reach the room".
- When the host's internet provider shares one internet address between many homes, the room now says the connection doesn't let friends in from outside, and that someone else can host. It no longer asks the host to change a router setting that wouldn't help.

## v1.5.0: More players on the DS
### New
- Nintendo DS rooms take as many players as the game does, not just two: four in Mario Party DS, up to eight in Mario Kart DS's own wireless races. With three or more, the host starts the wireless play in the game and everyone joins it; the room says so.
### Improved
- The Legend of Zelda: Breath of the Wild shows its Switch box art in the library, like the other games.
- Joining a room tries again for a few seconds if the first try doesn't get through.
### Fixed
- When the host's computer leaves a game, everyone else sees a plain message instead of a technical one.
- Nintendo 64 games played online on an Intel Mac stay in step with everyone else's, instead of drifting and catching up with the host's every few seconds.

## v1.4.0: A new library
### New
- A new look for the library: your games shown by their covers, each system under its own coloured heading, with a page for each game that shows its details, your time played and your save slots.
- Save states for the games Retro Pocket plays in its own window (Game Boy, Game Boy Color, Game Boy Advance, NES, Super Nintendo, and Nintendo 64 when no Nintendo 64 emulator is installed): four slots per game. Save, load or reset from the Menu (Esc) in the library while you play, or start a game from one of its slots on its page.
- A Patch Notes page that shows what changed in every release.
- Light and dark modes. Retro Pocket follows your computer's setting until you pick one.
### Improved
- The update button sits next to the version number, and an update shows its progress until Retro Pocket restarts.
- Online play opens from a game's page (or press O), with a button that copies your invite code.
- The library lists only the games in your games folder. Open the folder from the library, and new games show up when you come back.
- Each game's page names its developer and genre.

## v1.3.0: Play together online
### New
- Play online with friends: host a room from the library and send your invite code, or join a friend's room with theirs. Windows, Mac and Linux computers can play together.
- Nintendo Entertainment System and Super Nintendo games, Wii U games, and Switch games (with an emulator you install yourself).
- Kirby, Smash Bros. and Zelda shelves, and more Mario games: twenty more games in all.
- Game Boy and Game Boy Advance games that link up, such as trading and battling in Pokémon, work through a room.
- Mario Kart DS and Super Smash Bros. Brawl can play their own online modes again, in a Nintendo WFC room.
- "Update to … available!": one click downloads the new version, installs it and restarts Retro Pocket.
### Improved
- Rooms are private: only people with the invite code can join, and everything sent between players is encrypted.
- The first time you host on Windows, Retro Pocket sets up Windows Firewall after one question, so friends can reach your room.
- Retro Pocket sets up more home routers by itself, so friends outside your home can join.
- Nintendo 64 games play in Retro Pocket's own player when no Nintendo 64 emulator is installed.
- DS games use melonDS on every computer, and a DS player who joins a room finds the host's game without typing an address.
- An update waits while a game or an online room is open, then installs.
### Fixed
- Mac apps opened straight from Downloads, or from another folder macOS protects, can update themselves.
- Nintendo 64 games stay in step when Macs with Apple chips play with Windows or Linux computers.
- When an update can't be put in place on Windows or Linux, the version you had starts again instead of staying closed.

## v1.2.0: A face for Retro Pocket
### New
- A launch screen: a pixel-art handheld rises out of a pocket while your games load. Press any key or click to skip it.
- Retro Pocket's logo, as the window's icon.
- The Mac apps have their own icon in Finder and the Dock.

## v1.1.0: Updates by themselves
### New
- Retro Pocket checks for a new version once a day and shows an Update button when there is one.
- An update is downloaded, checked to be complete and unchanged, and put in place when Retro Pocket restarts. Your saves, settings and games stay.
- If an update can't be installed, the version you had is put back, and the next start says what happened.

## v1.0.0: First release
### New
- A library for your Pokémon and Mario games on Windows, Mac (Apple chips and Intel) and Linux.
- Plays Game Boy, Game Boy Color, Game Boy Advance, DS, 3DS and Nintendo 64 games, and GameCube and Pokémon mini games with their emulators installed.
- The Windows and Mac downloads include Python and the emulators for those games, so there's nothing else to install.
- Put your games in the roms folder: Retro Pocket recognizes them by what's inside, so file names don't matter.
- Each game's box art, downloaded the first time it's shown.

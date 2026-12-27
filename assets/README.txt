Art for the lore site.

VAKT_Arcane_Heraldic_Crest.png
    The party emblem (page header, welcome screen, browser-tab icon),
    set by `emblem` under [party] in config/rag.toml.

VAKT_ Twilight Guardians Assemble.png
    The whole party: the top of Home and behind the sign-in page, set by
    `banner` under [party] in config/rag.toml. Where each character stands
    in it is `banner_x` / `banner_y` in config/party.toml.

One folder per character, named after them (Kael, Vaelor, Thalion, Arnok,
Riven, Hasaneen, Ronald Raddish; a nickname like "Raddish" works too):
    portrait.png    shown on their page and in the party list. Without a file
                    called portrait, the folder's first image is used.
                    .png .jpg .webp all work; square-ish images crop best.
    full.png        the full-body picture on their page, in an arch. Without
                    one, the folder's one other picture is used.
    full.mp4        a short looping video (or .webm, or an animated GIF): it
                    moves in place of full.png, which shows while it loads.
    voice.mp3       what they say when their player signs in (.m4a .ogg .wav
                    work too); their page has a button to hear it again.
    anything else   free to keep here (more art, maps, tokens).

DM/ -- the Dungeon Master plays no one, so this folder greets them at sign-in:
    full.png or full.mp4, and voice.mp3, as in a character's folder. Without
    a picture, the whole party picture greets them.

comics/ -- one folder per comic, named after it (comics/Two Minutes/):
    01.jpeg, 02.jpeg, ...   its pages, read in number order (2 before 10)
    comic.toml              optional: title, summary, date, characters

Players (and the DM, or an admin) can also change a character's full picture
and voice on the site: "Change picture or voice" on their page. What they put
up is kept in data/art/<character>/ and leaves the files here alone; choosing
"The original" there goes back to them.

Changes show on the next page reload; no restart needed.

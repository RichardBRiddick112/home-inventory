# Home Inventory

A tiny self-hosted app for keeping track of what is where in your house.

**Rooms › Bins › Items.** Items can live in a bin or sit loose in a room.

- Pick a room (e.g. *Office*), pick a bin, add an item (with optional quantity and notes)
- Move items between rooms and bins
- Search bar on every screen shows each match's location (e.g. `Office › Desk drawer`)
- Add, rename, move, and delete rooms and bins
- Phone-friendly; works in dark mode; you can "Add to Home Screen" for an app-like icon

No external dependencies: Python standard library + SQLite, in a ~70 MB Alpine image.

## Run it

You need Docker with the Compose plugin.

```bash
cd home-inventory
docker compose up -d --build
```

Then open `http://<your-server-ip>:8080` on your phone or computer.

Your data is saved to `./data/inventory.db` next to `docker-compose.yml`, so it survives restarts, rebuilds, and updates.

## Install with one file (Unraid, Portainer, Synology)

GitHub Actions builds a Docker image on every push to `main` and publishes it to `ghcr.io/richardbriddick112/home-inventory:latest`. `docker-compose.install.yml` uses that image, so the server only needs that one file. On Unraid, paste it into a new Compose Manager stack. Data is stored in `/mnt/user/appdata/home-inventory`.

The image is private by default, so either make the package public or run `docker login ghcr.io` on the server once. The comments in the file explain both.

## Common tasks

| Task | Command |
|---|---|
| Stop | `docker compose down` |
| View logs | `docker compose logs -f` |
| Update after editing files | `docker compose up -d --build` |
| Back up | copy `data/inventory.db` somewhere safe (stop the container first for a clean copy) |
| Change port | edit `"8080:8080"` in `docker-compose.yml` to e.g. `"9000:8080"` |

## Without Compose

```bash
docker build -t home-inventory .
docker run -d --name home-inventory -p 8080:8080 -v "$(pwd)/data:/data" --restart unless-stopped home-inventory
```

## Notes

- There is no login. Keep it on your home network (don't port-forward it to the internet). If you want remote access, put it behind a VPN such as Tailscale or WireGuard.
- Deleting a room deletes its bins and items. Deleting a bin lets you choose to keep its items (they move into the room) or delete them too.

## Files

```
Dockerfile           # python:3.13-alpine image
docker-compose.yml   # port 8080, ./data volume
app/server.py        # JSON API + static file server (stdlib only)
app/static/          # single-page mobile web UI
```

## Browser-only demo

`demo/index.html` is a self-contained version of the app that runs entirely in the browser with sample data (saved to the browser's local storage, no server needed). Open the file directly to try it. The server version has the same UI: add an item from any screen with a location picker, collapsible bins that list their items, and items with the same name grouped with a combined quantity.

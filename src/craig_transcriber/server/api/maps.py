"""
Maps: pictures in data/Maps with a pin for each place, their roads, and travel times.
"""
from __future__ import annotations

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile

from ...llm.base import LLMUnavailable
from ...rag.party import image_version
from ..shared import MapChange, MapsOrder, PinRequest, RoadChange, RoadCut, RoadRequest, RouteFields, sentence
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _after_change, can, config, engine, lore = site._after_change, site.can, site.config, site.engine, site.lore
    read_upload, require, send_image = site.read_upload, site.require, site.send_image

    # -- maps: pictures in data/Maps, with a pin for each place on them ------------

    def maps_view(request: Request, **extra) -> dict:
        maps = []
        for m in lore.maps.all():
            path = lore.maps.dir / m["file"]
            size = lore.maps.size(path)
            maps.append(m | {"url": f"/api/maps/{m['id']}/image?v={image_version(path)}",
                             "w": size[0] if size else None, "h": size[1] if size else None})
        return {"maps": maps, "can_edit": can(request, "maps"), "can_routes": can(request, "routes"),
                "max_mb": config.server.max_upload_mb, "routes": lore.routes.all()} | extra

    def map_call(call):
        try:
            return call()
        except KeyError as exc:
            raise HTTPException(404, "no such map or pin") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    @app.get("/api/maps")
    def maps_list(request: Request):
        return maps_view(request)

    @app.get("/api/maps/{map_id}/image", include_in_schema=False)
    def map_image(request: Request, map_id: str, w: int | None = None, v: str = ""):
        return send_image(request, map_call(lambda: lore.maps.path(map_id)), w, v)

    @app.post("/api/maps")
    def maps_add(request: Request, file: UploadFile = File(...), name: str = Form(""), parent: str = Form("")):
        by = require(request, "maps", "add maps")
        added = map_call(lambda: lore.maps.add(name, *read_upload(file), by, parent))
        return maps_view(request, added=added["id"])

    @app.put("/api/maps/order")
    def maps_arrange(request: Request, req: MapsOrder):
        """The maps' order on the Maps page (and for Previous and Next), with their names."""
        by = require(request, "maps", "change the maps")
        map_call(lambda: lore.maps.arrange([m.model_dump() for m in req.maps], by))
        return maps_view(request)

    @app.put("/api/maps/{map_id}")
    def maps_change(request: Request, map_id: str, req: MapChange):
        by = require(request, "maps", "change the maps")
        map_call(lambda: lore.maps.change(map_id, req.model_dump(exclude_none=True), by))
        return maps_view(request)

    @app.delete("/api/maps/{map_id}")
    def maps_delete(request: Request, map_id: str):
        require(request, "maps", "delete maps")
        map_call(lambda: lore.maps.delete(map_id))
        return maps_view(request, deleted=map_id)

    @app.post("/api/maps/{map_id}/find")
    def maps_find(request: Request, map_id: str):
        """Where the places' names are written on the map, read by the AI: pins to suggest, nothing saved."""
        require(request, "maps", "find the places on the maps")
        llm = engine.story_llm
        try:
            found = lore.maps.read(map_id, llm)
        except KeyError as exc:
            raise HTTPException(404, "no such map") from exc
        except LLMUnavailable as exc:
            raise HTTPException(503, f"The AI can't look at it now: {sentence(str(exc))}") from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(502, sentence(str(exc))) from exc
        return found | {"model": getattr(llm, "last_used", None) or llm.describe()}

    def pin_fields(req: PinRequest, by: str) -> tuple[dict, bool]:
        """The pin's fields, making its place first when it's a new one. True when a place was made."""
        fields = req.model_dump(exclude_none=True, exclude={"new_place"})
        if not (req.new_place or "").strip():
            return fields, False
        before = {p["note"] for p in lore.places()}
        fields["place"] = map_call(lambda: lore.new_place(req.new_place, by))
        fields.pop("map", None)
        return fields, fields["place"] not in before

    @app.post("/api/maps/{map_id}/pins")
    def pins_add(request: Request, map_id: str, req: PinRequest):
        by = require(request, "maps", "pin places on the maps")
        map_call(lambda: lore.maps.get(map_id))        # before making a place for a map that isn't there
        fields, made = pin_fields(req, by)
        pin = map_call(lambda: lore.maps.add_pin(map_id, fields, by))
        view = maps_view(request, pin=pin["id"])
        return _after_change(view) if made else view

    @app.put("/api/maps/{map_id}/pins/{pin_id}")
    def pins_change(request: Request, map_id: str, pin_id: str, req: PinRequest):
        by = require(request, "maps", "move the pins")
        fields, made = pin_fields(req, by)
        map_call(lambda: lore.maps.change_pin(map_id, pin_id, fields, by))
        view = maps_view(request, pin=pin_id)
        return _after_change(view) if made else view

    @app.delete("/api/maps/{map_id}/pins/{pin_id}")
    def pins_delete(request: Request, map_id: str, pin_id: str):
        require(request, "maps", "take pins off the maps")
        map_call(lambda: lore.maps.delete_pin(map_id, pin_id))
        return maps_view(request)

    @app.post("/api/maps/{map_id}/roads")
    def roads_add(request: Request, map_id: str, req: RoadRequest):
        """A road drawn on the map by hand: where it meets a road drawn before, that one forks there."""
        by = require(request, "maps", "draw roads on the maps")
        fields = {"start": req.start.model_dump(exclude_none=True), "end": req.end.model_dump(exclude_none=True),
                  "points": [list(p) for p in req.points]}
        road = map_call(lambda: lore.maps.add_road(map_id, fields, by))
        return maps_view(request, road=road["id"])

    @app.put("/api/maps/{map_id}/roads/{road_id}")
    def roads_change(request: Request, map_id: str, road_id: str, req: RoadChange):
        """A road's bends dragged, added or taken off, or its name or kind; its ends stay."""
        by = require(request, "maps", "change the roads on the maps")
        fields = req.model_dump(exclude_none=True)
        if "points" in fields:
            fields["points"] = [list(p) for p in fields["points"]]
        map_call(lambda: lore.maps.change_road(map_id, road_id, fields, by))
        return maps_view(request, road=road_id)

    @app.post("/api/maps/{map_id}/roads/{road_id}/cut")
    def roads_cut(request: Request, map_id: str, road_id: str, req: RoadCut):
        """Part of a road taken off, between two spots on it; the rest stays."""
        require(request, "maps", "take roads off the maps")
        map_call(lambda: lore.maps.cut_road(map_id, road_id, list(req.start), list(req.end)))
        return maps_view(request)

    @app.delete("/api/maps/{map_id}/roads/{road_id}")
    def roads_delete(request: Request, map_id: str, road_id: str):
        require(request, "maps", "take roads off the maps")
        map_call(lambda: lore.maps.delete_road(map_id, road_id))
        return maps_view(request)

    # -- travel times between places (rag/routes.py) ---------------------------------

    def route_call(call):
        try:
            call()
        except KeyError as exc:
            raise HTTPException(404, "no such route") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return {"routes": lore.routes.all()}       # the chat reads them as they are: nothing to index

    @app.post("/api/routes")
    def routes_add(request: Request, req: RouteFields):
        """How long the trip takes between two places, both ways."""
        by = require(request, "routes", "add travel times")
        return route_call(lambda: lore.routes.add(req.model_dump(by_alias=True, exclude_none=True), by))

    @app.put("/api/routes/{route_id}")
    def routes_change(request: Request, route_id: str, req: RouteFields):
        by = require(request, "routes", "change travel times")
        return route_call(lambda: lore.routes.change(route_id, req.model_dump(by_alias=True, exclude_none=True), by))

    @app.delete("/api/routes/{route_id}")
    def routes_delete(request: Request, route_id: str):
        require(request, "routes", "remove travel times")
        return route_call(lambda: lore.routes.delete(route_id))

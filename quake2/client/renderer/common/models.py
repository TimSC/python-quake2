"""Registering the models (gl1_model.c's and gl3_model.c's entry points):
the renderer's side of the model cache (model_cache.py).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import Any

from quake2.client.renderer import model_cache, shared


class Models:
    """The renderer's methods: Registering and loading the models."""

    def make_model_cache(self, subdivide_surface: Callable[[Any, Any], None],
                         build_polygon: Callable[[Any, Any], None],
                         md3: bool = False) -> model_cache.ModelCache:
        """The model cache, loading with the renderer's images and lightmaps,
        and its way of cutting up the warps and making the polygons (md3: an
        .md2's .md3 in its place)."""
        return model_cache.ModelCache(model_cache.ModelHooks(
            find_image=self.find_image,
            notexture=lambda: self.notexture,
            subdivide_surface=subdivide_surface,
            fix_surface_sky=lambda: bool(self.cvars.r_fixsurfsky.value),
            begin_lightmaps=self.begin_building_lightmaps,
            create_surface_lightmap=self.create_surface_lightmap,
            build_polygon=build_polygon,
            end_lightmaps=self.end_building_lightmaps,
            load_file=lambda name: self.ri.load_file(name),
            free_file=lambda buf: self.ri.free_file(buf),
            cvar_get=lambda *args: self.ri.cvar_get(*args),
            md3=md3,
        ))

    def init_models(self) -> None:
        self.models.init()

    def cluster_pvs(self, cluster: int, model_: shared.Model):
        return self.models.cluster_pvs(cluster, model_)

    def model_list_command(self) -> None:
        self.models.list_command()

    def free_all_models(self) -> None:
        self.models.free_all()

    def begin_registration(self, map_name: str) -> None:
        """Specifies the model that will be used as the world."""
        self.view.old_cluster = -1  # force markleafs
        self.view.world_model = self.models.begin_registration(map_name)
        self.view.cluster = -1

    def register_model(self, name: str) -> shared.Model | None:
        return self.models.register(name, self.view.world_model)

    def end_registration(self) -> None:
        self.models.end_registration(self.image_has_free_space,
                                     self.free_unused_images)

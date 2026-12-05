"""
 * Copyright (C) 1997-2001 Id Software, Inc.
 * Copyright (C) 2016-2017 Daniel Gibson
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or (at
 * your option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
 *
 * See the GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA 02111-1307,
 * USA.
 *
 * =======================================================================
 *
 * Model loading and caching for gl3 (client/refresh/model_cache.py).
 *
 * =======================================================================
"""

from quake2.client.renderer import model_cache, shared
from quake2.client.renderer.gl3 import image, lightmap, main, misc, warp

cache = model_cache.ModelCache(model_cache.ModelHooks(
    find_image=lambda *args: image.find_image(*args),
    notexture=lambda: misc.notexture,
    subdivide_surface=lambda mod, surface: warp.subdivide_surface(mod, surface),
    fix_surface_sky=lambda: bool(main.cvars.r_fixsurfsky.value),
    begin_lightmaps=lambda mod: lightmap.begin_building_lightmaps(mod),
    create_surface_lightmap=lambda surface: lightmap.create_surface_lightmap(surface),
    build_polygon=lambda mod, surface: lightmap.build_polygon_from_surface(mod, surface),
    end_lightmaps=lambda: lightmap.end_building_lightmaps(),
    load_file=lambda name: main.ri.load_file(name),
    free_file=lambda buf: main.ri.free_file(buf),
    cvar_get=lambda *args: main.ri.cvar_get(*args),
))


def init_models() -> None:
    cache.init()


def cluster_pvs(cluster: int, model_: shared.Model):
    return cache.cluster_pvs(cluster, model_)


def model_list_command() -> None:
    cache.list_command()


def free_all_models() -> None:
    cache.free_all()


def begin_registration(map_name: str) -> None:
    """Specifies the model that will be used as the world."""
    main.view.old_cluster = -1  # force markleafs
    main.state.current_lightmap = -1
    main.view.world_model = cache.begin_registration(map_name)
    main.view.cluster = -1


def register_model(name: str) -> shared.Model | None:
    return cache.register(name, main.view.world_model)


def end_registration() -> None:
    cache.end_registration(image.image_has_free_space, image.free_unused_images)

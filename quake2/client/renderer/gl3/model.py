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

import functools
from typing import TYPE_CHECKING

from quake2.client.renderer import shared
from quake2.client.renderer.gl3 import image

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer


def init_models(r: "Gl3Renderer") -> None:
    r.models.init()


def cluster_pvs(r: "Gl3Renderer", cluster: int, model_: shared.Model):
    return r.models.cluster_pvs(cluster, model_)


def model_list_command(r: "Gl3Renderer") -> None:
    r.models.list_command()


def free_all_models(r: "Gl3Renderer") -> None:
    r.models.free_all()


def begin_registration(r: "Gl3Renderer", map_name: str) -> None:
    """Specifies the model that will be used as the world."""
    r.view.old_cluster = -1  # force markleafs
    r.state.current_lightmap = -1
    r.view.world_model = r.models.begin_registration(map_name)
    r.view.cluster = -1


def register_model(r: "Gl3Renderer", name: str) -> shared.Model | None:
    return r.models.register(name, r.view.world_model)


def end_registration(r: "Gl3Renderer") -> None:
    r.models.end_registration(functools.partial(image.image_has_free_space, r),
                              functools.partial(image.free_unused_images, r))

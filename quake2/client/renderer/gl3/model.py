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

from typing import TYPE_CHECKING

from quake2.client.renderer import shared

if TYPE_CHECKING:
    pass


class Models:
    """The renderer's methods: Registering and loading the models."""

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
        self.state.current_lightmap = -1
        self.view.world_model = self.models.begin_registration(map_name)
        self.view.cluster = -1

    def register_model(self, name: str) -> shared.Model | None:
        return self.models.register(name, self.view.world_model)

    def end_registration(self) -> None:
        self.models.end_registration(self.image_has_free_space,
                                     self.free_unused_images)

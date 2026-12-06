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
 * Model loading and caching for gl3 (client/renderer/model_cache.py and
 * common/models.py).
 *
 * =======================================================================
"""

from quake2.client.renderer.common import models as common_models


class Models(common_models.Models):
    """The renderer's methods: Registering and loading the models."""

    def begin_registration(self, map_name: str) -> None:
        """Specifies the model that will be used as the world (and forgets the
        bound lightmap)."""
        self.state.current_lightmap = -1
        super().begin_registration(map_name)

"""gl3's shaders (Yamagi's gl3_shaders.c): the GLSL sources, compiling and
linking them, their uniform blocks, and the uniform buffers they read.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import ctypes
from typing import TYPE_CHECKING, Any

from OpenGL import GL

from quake2.client.renderer.gl3 import hmm
from quake2.client.renderer.gl3 import state as local
from quake2.engine import shared

if TYPE_CHECKING:
    pass

# the uniform buffers' binding points
BINDING_UNICOMMON = 0
BINDING_UNI2D = 1
BINDING_UNI3D = 2
BINDING_UNILIGHTS = 3

FLOAT_SIZE = 4
GLSL_VERSION = "#version 150\n"  # desktop GL


# The GLSL sources

VERTEX_2D = """
		in vec2 position; // GL3_ATTRIB_POSITION
		in vec2 texCoord; // GL3_ATTRIB_TEXCOORD

		// for UBO shared between 2D shaders
		layout (std140) uniform uni2D
		{
			mat4 trans;
		};

		out vec2 passTexCoord;

		void main()
		{
			gl_Position = trans * vec4(position, 0.0, 1.0);
			passTexCoord = texCoord;
		}
"""

FRAGMENT_2D = """
		in vec2 passTexCoord;

		// for UBO shared between all shaders (incl. 2D)
		layout (std140) uniform uniCommon
		{
			float gamma;
			float intensity;
			float intensity2D; // for HUD, menu etc

			vec4 color;
		};

		uniform sampler2D tex;

		out vec4 outColor;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);
			// the gl1 renderer used glAlphaFunc(GL_GREATER, 0.666);
			// and glEnable(GL_ALPHA_TEST); for 2D rendering
			// this should do the same
			if(texel.a <= 0.666)
				discard;

			// apply gamma correction and intensity
			texel.rgb *= intensity2D;
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_2D_TINTED = """
		in vec2 passTexCoord;

		// for UBO shared between all shaders (incl. 2D)
		layout (std140) uniform uniCommon
		{
			float gamma;
			float intensity;
			float intensity2D; // for HUD, menu etc

			vec4 color;
		};

		uniform sampler2D tex;

		out vec4 outColor;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			if(texel.a <= 0.666)
				discard;

			// apply color tint
			texel.rgb *= color.rgb;

			// apply gamma correction and intensity
			texel.rgb *= intensity2D;
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a;
		}
"""

FRAGMENT_2D_POSTPROCESS = """
		in vec2 passTexCoord;

		uniform sampler2D tex;
		uniform vec4 v_blend;

		out vec4 outColor;

		void main()
		{
			// no gamma or intensity here, it has been applied before
			// (this is just for postprocessing)
			vec4 res = texture(tex, passTexCoord);
			// apply the v_blend, usually blended as a colored quad with:
			// glBlendEquation(GL_FUNC_ADD); glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
			res.rgb = v_blend.a * v_blend.rgb + (1.0 - v_blend.a)*res.rgb;
			outColor =  res;
		}
"""

FRAGMENT_2D_POSTPROCESS_WATER = """
		in vec2 passTexCoord;

		const float PI = 3.14159265358979323846;

		uniform sampler2D tex;

		uniform float time;
		uniform vec4 v_blend;

		out vec4 outColor;

		void main()
		{
			vec2 uv = passTexCoord;

			// warping based on vkquake2
			// here uv is always between 0 and 1 so ignore all that scrWidth and gl_FragCoord stuff
			//float sx = pc.scale - abs(pc.scrWidth  / 2.0 - gl_FragCoord.x) * 2.0 / pc.scrWidth;
			//float sy = pc.scale - abs(pc.scrHeight / 2.0 - gl_FragCoord.y) * 2.0 / pc.scrHeight;
			float sx = 1.0 - abs(0.5-uv.x)*2.0;
			float sy = 1.0 - abs(0.5-uv.y)*2.0;
			float xShift = 2.0 * time + uv.y * PI * 10.0;
			float yShift = 2.0 * time + uv.x * PI * 10.0;
			vec2 distortion = vec2(sin(xShift) * sx, sin(yShift) * sy) * 0.00666;

			uv += distortion;
			uv = clamp(uv, vec2(0.0, 0.0), vec2(1.0, 1.0));

			// no gamma or intensity here, it has been applied before
			// (this is just for postprocessing)
			vec4 res = texture(tex, uv);
			// apply the v_blend, usually blended as a colored quad with:
			// glBlendEquation(GL_FUNC_ADD); glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
			res.rgb = v_blend.a * v_blend.rgb + (1.0 - v_blend.a)*res.rgb;
			outColor =  res;
		}
"""

VERTEX_2D_COLOR = """
		in vec2 position; // GL3_ATTRIB_POSITION

		// for UBO shared between 2D shaders
		layout (std140) uniform uni2D
		{
			mat4 trans;
		};

		void main()
		{
			gl_Position = trans * vec4(position, 0.0, 1.0);
		}
"""

FRAGMENT_2D_COLOR = """
		// for UBO shared between all shaders (incl. 2D)
		layout (std140) uniform uniCommon
		{
			float gamma;
			float intensity;
			float intensity2D; // for HUD, menus etc

			vec4 color;
		};

		out vec4 outColor;

		void main()
		{
			vec3 col = color.rgb * intensity2D;
			outColor.rgb = pow(col, vec3(gamma));
			outColor.a = color.a;
		}
"""

VERTEX_COMMON_3D = """
		in vec3 position;   // GL3_ATTRIB_POSITION
		in vec2 texCoord;   // GL3_ATTRIB_TEXCOORD
		in vec2 lmTexCoord; // GL3_ATTRIB_LMTEXCOORD
		in vec4 vertColor;  // GL3_ATTRIB_COLOR
		in vec3 normal;     // GL3_ATTRIB_NORMAL
		in uint lightFlags; // GL3_ATTRIB_LIGHTFLAGS

		out vec2 passTexCoord;

		// for UBO shared between all 3D shaders
		layout (std140) uniform uni3D
		{
			mat4 transProjView;
			mat4 transModel;

			float scroll; // for SURF_FLOWING
			float time;
			float alpha;
			float overbrightbits;
			float particleFadeFactor;
			float lightScaleForTurb; // surfaces with SURF_DRAWTURB (water,
                                                            lava) don't have lightmaps, use this instead
			float _pad_1; // AMDs legacy windows driver needs this, otherwise uni3D has wrong size
			float _pad_2;
		};
"""

FRAGMENT_COMMON_3D = """
		in vec2 passTexCoord;

		out vec4 outColor;

		// for UBO shared between all shaders (incl. 2D)
		layout (std140) uniform uniCommon
		{
			float gamma; // this is 1.0/vid_gamma
			float intensity;
			float intensity2D; // for HUD, menus etc

			vec4 color; // really?
		};
		// for UBO shared between all 3D shaders
		layout (std140) uniform uni3D
		{
			mat4 transProjView;
			mat4 transModel;

			float scroll; // for SURF_FLOWING
			float time;
			float alpha;
			float overbrightbits;
			float particleFadeFactor;
			float lightScaleForTurb; // surfaces with SURF_DRAWTURB (water,
                                                            lava) don't have lightmaps, use this instead
			float _pad_1; // AMDs legacy windows driver needs this, otherwise uni3D has wrong size
			float _pad_2;
		};
"""

VERTEX_3D = """
		// it gets attributes and uniforms from vertexCommon3D

		void main()
		{
			passTexCoord = texCoord;
			gl_Position = transProjView * transModel * vec4(position, 1.0);
		}
"""

VERTEX_3D_FLOW = """
		// it gets attributes and uniforms from vertexCommon3D

		void main()
		{
			passTexCoord = texCoord + vec2(scroll, 0.0);
			gl_Position = transProjView * transModel * vec4(position, 1.0);
		}
"""

VERTEX_3D_LM = """
		// it gets attributes and uniforms from vertexCommon3D

		out vec2 passLMcoord;
		out vec3 passWorldCoord;
		out vec3 passNormal;
		flat out uint passLightFlags;

		void main()
		{
			passTexCoord = texCoord;
			passLMcoord = lmTexCoord;
			vec4 worldCoord = transModel * vec4(position, 1.0);
			passWorldCoord = worldCoord.xyz;
			vec4 worldNormal = transModel * vec4(normal, 0.0f);
			passNormal = normalize(worldNormal.xyz);
			passLightFlags = lightFlags;

			gl_Position = transProjView * worldCoord;
		}
"""

VERTEX_3D_LM_FLOW = """
		// it gets attributes and uniforms from vertexCommon3D

		out vec2 passLMcoord;
		out vec3 passWorldCoord;
		out vec3 passNormal;
		flat out uint passLightFlags;

		void main()
		{
			passTexCoord = texCoord + vec2(scroll, 0.0);
			passLMcoord = lmTexCoord;
			vec4 worldCoord = transModel * vec4(position, 1.0);
			passWorldCoord = worldCoord.xyz;
			vec4 worldNormal = transModel * vec4(normal, 0.0f);
			passNormal = normalize(worldNormal.xyz);
			passLightFlags = lightFlags;

			gl_Position = transProjView * worldCoord;
		}
"""

FRAGMENT_3D = """
		// it gets attributes and uniforms from fragmentCommon3D

		uniform sampler2D tex;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			// apply intensity and gamma
			texel.rgb *= intensity;
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a*alpha; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_3D_WATER = """
		// it gets attributes and uniforms from fragmentCommon3D

		uniform sampler2D tex;

		void main()
		{
			vec2 tc = passTexCoord;
			tc.s += sin( passTexCoord.t*0.125 + time ) * 4.0;
			tc.s += scroll;
			tc.t += sin( passTexCoord.s*0.125 + time ) * 4.0;
			tc *= 1.0/64.0; // do this last

			vec4 texel = texture(tex, tc);

			// apply intensity and gamma
			texel.rgb *= intensity * lightScaleForTurb;
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a*alpha; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_3D_LM = """
		// it gets attributes and uniforms from fragmentCommon3D

		struct DynLight { // gl3UniDynLight in C
			vec3 lightOrigin;
			float _pad;
			//vec3 lightColor;
			//float lightIntensity;
			vec4 lightColor; // .a is intensity; this way it also works on OSX...
			// (otherwise lightIntensity always contained 1 there)
		};

		layout (std140) uniform uniLights
		{
			DynLight dynLights[32];
			uint numDynLights;
			uint _pad1; uint _pad2; uint _pad3; // FFS, AMD!
		};

		uniform sampler2D tex;

		uniform sampler2D lightmap0;
		uniform sampler2D lightmap1;
		uniform sampler2D lightmap2;
		uniform sampler2D lightmap3;

		uniform vec4 lmScales[4];

		in vec2 passLMcoord;
		in vec3 passWorldCoord;
		in vec3 passNormal;
		flat in uint passLightFlags;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			// apply intensity
			texel.rgb *= intensity;

			// apply lightmap
			vec4 lmTex = texture(lightmap0, passLMcoord) * lmScales[0];
			lmTex     += texture(lightmap1, passLMcoord) * lmScales[1];
			lmTex     += texture(lightmap2, passLMcoord) * lmScales[2];
			lmTex     += texture(lightmap3, passLMcoord) * lmScales[3];

			if(passLightFlags != 0u)
			{
				// TODO: or is hardcoding 32 better?
				for(uint i=0u; i<numDynLights; ++i)
				{
					// I made the following up, it's probably not too cool..
					// it basically checks if the light is on the right side of the surface
					// and, if it is, sets intensity according to distance between light and pixel on surface

					// dyn light number i does not affect this plane, just skip it
					if((passLightFlags & (1u << i)) == 0u)  continue;

					float intens = dynLights[i].lightColor.a;

					vec3 lightToPos = dynLights[i].lightOrigin - passWorldCoord;
					float distLightToPos = length(lightToPos);
					float fact = max(0.0, intens - distLightToPos - 52.0);

					// move the light source a bit further above the surface
					// => helps if the lightsource is so close to the surface (e.g. grenades, rockets)
					//    that the dot product below would return 0
					// (light sources that are below the surface are filtered out by lightFlags)
					lightToPos += passNormal*32.0;

					// also factor in angle between light and point on surface
					fact *= max(0.0, dot(passNormal, normalize(lightToPos)));


					lmTex.rgb += dynLights[i].lightColor.rgb * fact * (1.0/256.0);
				}
			}

			lmTex.rgb *= overbrightbits;
			outColor = lmTex*texel;
			outColor.rgb = pow(outColor.rgb, vec3(gamma)); // apply gamma correction to result

			outColor.a = 1.0; // lightmaps aren't used with translucent surfaces
		}
"""

FRAGMENT_3D_LM_NO_COLOR = """
		// it gets attributes and uniforms from fragmentCommon3D

		struct DynLight { // gl3UniDynLight in C
			vec3 lightOrigin;
			float _pad;
			//vec3 lightColor;
			//float lightIntensity;
			vec4 lightColor; // .a is intensity; this way it also works on OSX...
			// (otherwise lightIntensity always contained 1 there)
		};

		layout (std140) uniform uniLights
		{
			DynLight dynLights[32];
			uint numDynLights;
			uint _pad1; uint _pad2; uint _pad3; // FFS, AMD!
		};

		uniform sampler2D tex;

		uniform sampler2D lightmap0;
		uniform sampler2D lightmap1;
		uniform sampler2D lightmap2;
		uniform sampler2D lightmap3;

		uniform vec4 lmScales[4];

		in vec2 passLMcoord;
		in vec3 passWorldCoord;
		in vec3 passNormal;
		flat in uint passLightFlags;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			// apply intensity
			texel.rgb *= intensity;

			// apply lightmap
			vec4 lmTex = texture(lightmap0, passLMcoord) * lmScales[0];
			lmTex     += texture(lightmap1, passLMcoord) * lmScales[1];
			lmTex     += texture(lightmap2, passLMcoord) * lmScales[2];
			lmTex     += texture(lightmap3, passLMcoord) * lmScales[3];

			if(passLightFlags != 0u)
			{
				// TODO: or is hardcoding 32 better?
				for(uint i=0u; i<numDynLights; ++i)
				{
					// I made the following up, it's probably not too cool..
					// it basically checks if the light is on the right side of the surface
					// and, if it is, sets intensity according to distance between light and pixel on surface

					// dyn light number i does not affect this plane, just skip it
					if((passLightFlags & (1u << i)) == 0u)  continue;

					float intens = dynLights[i].lightColor.a;

					vec3 lightToPos = dynLights[i].lightOrigin - passWorldCoord;
					float distLightToPos = length(lightToPos);
					float fact = max(0.0, intens - distLightToPos - 52.0);

					// move the light source a bit further above the surface
					// => helps if the lightsource is so close to the surface (e.g. grenades, rockets)
					//    that the dot product below would return 0
					// (light sources that are below the surface are filtered out by lightFlags)
					lightToPos += passNormal*32.0;

					// also factor in angle between light and point on surface
					fact *= max(0.0, dot(passNormal, normalize(lightToPos)));


					lmTex.rgb += dynLights[i].lightColor.rgb * fact * (1.0/256.0);
				}
			}

			// turn lightcolor into grey for gl3_colorlight 0
			lmTex.rgb = vec3(0.333 * (lmTex.r+lmTex.g+lmTex.b));

			lmTex.rgb *= overbrightbits;
			outColor = lmTex*texel;
			outColor.rgb = pow(outColor.rgb, vec3(gamma)); // apply gamma correction to result

			outColor.a = 1; // lightmaps aren't used with translucent surfaces
		}
"""

FRAGMENT_3D_COLOR = """
		// it gets attributes and uniforms from fragmentCommon3D

		void main()
		{
			vec4 texel = color;

			// apply gamma correction and intensity
			// texel.rgb *= intensity; TODO: use intensity here? (this is used for beams)
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a*alpha; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_3D_SKY = """
		// it gets attributes and uniforms from fragmentCommon3D

		uniform sampler2D tex;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			// TODO: something about GL_BLEND vs GL_ALPHATEST etc

			// apply gamma correction
			// texel.rgb *= intensity; // TODO: really no intensity for sky?
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a*alpha; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_3D_SPRITE = """
		// it gets attributes and uniforms from fragmentCommon3D

		uniform sampler2D tex;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			// apply gamma correction and intensity
			texel.rgb *= intensity;
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a*alpha; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_3D_SPRITE_ALPHA = """
		// it gets attributes and uniforms from fragmentCommon3D

		uniform sampler2D tex;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			if(texel.a <= 0.666)
				discard;

			// apply gamma correction and intensity
			texel.rgb *= intensity;
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			//outColor.a = texel.a*alpha; // I think alpha shouldn't be modified by gamma and intensity
			outColor.a = texel.a; // I think in this case alpha from uni3d shouldn't be used
		}
"""

VERTEX_3D_WATER = """
		// it gets attributes and uniforms from vertexCommon3D
		void main()
		{
			passTexCoord = texCoord;

			gl_Position = transProjView * transModel * vec4(position, 1.0);
		}
"""

VERTEX_ALIAS = """
		// it gets attributes and uniforms from vertexCommon3D

		out vec4 passColor;

		void main()
		{
			passColor = vertColor*overbrightbits;
			passTexCoord = texCoord;
			gl_Position = transProjView* transModel * vec4(position, 1.0);
		}
"""

FRAGMENT_ALIAS = """
		// it gets attributes and uniforms from fragmentCommon3D

		uniform sampler2D tex;

		in vec4 passColor;

		void main()
		{
			vec4 texel = texture(tex, passTexCoord);

			// apply gamma correction and intensity
			texel.rgb *= intensity;
			texel.a *= alpha; // is alpha even used here?
			texel *= min(vec4(1.5), passColor);

			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_ALIAS_COLOR = """
		// it gets attributes and uniforms from fragmentCommon3D

		in vec4 passColor;

		void main()
		{
			vec4 texel = passColor;

			// apply gamma correction and intensity
			// texel.rgb *= intensity; // TODO: color-only rendering probably shouldn't use intensity?
			texel.a *= alpha; // is alpha even used here?
			outColor.rgb = pow(texel.rgb, vec3(gamma));
			outColor.a = texel.a; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

VERTEX_PARTICLES = """
		// it gets attributes and uniforms from vertexCommon3D

		out vec4 passColor;

		void main()
		{
			passColor = vertColor;
			gl_Position = transProjView * transModel * vec4(position, 1.0);

			// abusing texCoord for pointSize, pointDist for particles
			float pointDist = texCoord.y*0.1; // with factor 0.1 it looks good.

			gl_PointSize = texCoord.x/pointDist;
		}
"""

FRAGMENT_PARTICLES = """
		// it gets attributes and uniforms from fragmentCommon3D

		in vec4 passColor;

		void main()
		{
			vec2 offsetFromCenter = 2.0*(gl_PointCoord - vec2(0.5,
                                                     0.5)); // normalize so offset is between 0 and 1 instead 0 and 0.5
			float distSquared = dot(offsetFromCenter, offsetFromCenter);
			if(distSquared > 1.0) // this makes sure the particle is round
				discard;

			vec4 texel = passColor;

			// apply gamma correction and intensity
			//texel.rgb *= intensity; TODO: intensity? Probably not?
			outColor.rgb = pow(texel.rgb, vec3(gamma));

			// I want the particles to fade out towards the edge, the following seems to look nice
			texel.a *= min(1.0, particleFadeFactor*(1.0 - distSquared));

			outColor.a = texel.a; // I think alpha shouldn't be modified by gamma and intensity
		}
"""

FRAGMENT_PARTICLES_SQUARE = """
		// it gets attributes and uniforms from fragmentCommon3D

		in vec4 passColor;

		void main()
		{
			// outColor = passColor;
			// so far we didn't use gamma correction for square particles, but this way
			// uniCommon is referenced so hopefully Intels Ivy Bridge HD4000 GPU driver
			// for Windows stops shitting itself (see https://github.com/yquake2/yquake2/issues/391)
			outColor.rgb = pow(passColor.rgb, vec3(gamma));
			outColor.a = passColor.a;
		}
"""


# ############## shader compile / link / init #####################


class Shaders:
    """The renderer's methods: The GLSL shaders: compiled, linked and their uniforms updated."""

    def _warning(self, text: str) -> None:
        self.ri.print(shared.PRINT_ALL, text)

    def compile_shader(self, kind: int, source: str, source2: str | None) -> int:
        shader = GL.glCreateShader(kind)
        sources = [GLSL_VERSION, source] + ([source2] if source2 is not None else [])
        GL.glShaderSource(shader, sources)
        GL.glCompileShader(shader)
        status = GL.glGetShaderiv(shader, GL.GL_COMPILE_STATUS)
        if isinstance(status, (list, tuple)):  # PyOpenGL gives a list or a number
            status = status[0]
        if status != GL.GL_TRUE:
            kind_name = "Vertex" if kind == GL.GL_VERTEX_SHADER else "Fragment"
            self.ri.error(shared.ERR_FATAL, f"ERROR: Compiling {kind_name} Shader failed: "
                             f"{GL.glGetShaderInfoLog(shader)}\n")
        return shader

    def create_shader_program(self, shaders: list[int]) -> int:
        """The program of the shaders, with the attributes in the same places in
        every program (so one vertex array serves several)."""
        program = GL.glCreateProgram()
        if program == 0:
            self.ri.error(shared.ERR_FATAL, "ERROR: Couldn't create a new Shader Program!\n")
        for shader in shaders:
            GL.glAttachShader(program, shader)
        for location, name in ((local.Attribute.POSITION, b"position"),
                               (local.Attribute.TEX_COORD, b"texCoord"),
                               (local.Attribute.LIGHTMAP_COORD, b"lmTexCoord"),
                               (local.Attribute.COLOR, b"vertColor"),
                               (local.Attribute.NORMAL, b"normal"),
                               (local.Attribute.LIGHT_FLAGS, b"lightFlags")):
            GL.glBindAttribLocation(program, location, name)
        GL.glLinkProgram(program)
        status = GL.glGetProgramiv(program, GL.GL_LINK_STATUS)
        if isinstance(status, (list, tuple)):
            status = status[0]
        if status != GL.GL_TRUE:
            self.ri.error(shared.ERR_FATAL, "ERROR: Linking shader program failed: "
                             f"{GL.glGetProgramInfoLog(program)}\n")
        for shader in shaders:
            GL.glDetachShader(program, shader)  # not needed once linked
        return program

    def _bind_block(self, program: int, name: str, binding: int, size: int, required: bool,
                    mismatch_detail: str = "") -> bool:
        """Binds the program's uniform block to its buffer, if the driver agrees
        on its size; False (with a warning) if not, or if a required one is
        missing. mismatch_detail ({0} the driver's size, {1} ours) follows the
        size warning."""
        index = GL.glGetUniformBlockIndex(program, name.encode())
        if index == GL.GL_INVALID_INDEX:
            if required:
                self._warning(f"WARNING: Couldn't find uniform block index '{name}'\n")
                return False
            return True
        block_size = (ctypes.c_int * 1)()  # PyOpenGL needs a ctypes buffer
        GL.glGetActiveUniformBlockiv(program, index, GL.GL_UNIFORM_BLOCK_DATA_SIZE, block_size)
        if block_size[0] != size:
            self._warning(f"WARNING: OpenGL driver disagrees with us about UBO size of '{name}'\n")
            if mismatch_detail:
                self._warning(mismatch_detail.format(block_size[0], size))
            return False
        GL.glUniformBlockBinding(program, index, binding)
        return True

    def _start_shader(self, info: Any, vertex: tuple[str, str | None], fragment: tuple[str,
                                                                                       str | None],
                      caller: str) -> list[int] | None:
        if info.program != 0:
            self._warning(f"WARNING: calling {caller} for gl3ShaderInfo_t that already has a "
                          "shaderProgram!\n")
            GL.glDeleteProgram(info.program)
        info.program = 0
        info.uni_lm_scales_or_time = -1
        info.uni_vblend = -1
        vertex_shader = self.compile_shader(GL.GL_VERTEX_SHADER, *vertex)
        if vertex_shader == 0:
            return None
        fragment_shader = self.compile_shader(GL.GL_FRAGMENT_SHADER, *fragment)
        if fragment_shader == 0:
            GL.glDeleteShader(vertex_shader)
            return None
        return [vertex_shader, fragment_shader]

    def init_shader_2d(self, info: Any, vertex: str, fragment: str, common_required: bool) -> bool:
        shaders = self._start_shader(info, (vertex, None), (fragment, None), "initShader2D")
        if shaders is None:
            return False
        program = self.create_shader_program(shaders)
        if program == 0:
            return False
        info.program = program
        self.state.use_program(program)
        if common_required and not self._bind_block(program, "uniCommon", BINDING_UNICOMMON,
                                                    8 * FLOAT_SIZE, True):
            return False
        if not self._bind_block(program, "uni2D", BINDING_UNI2D, 16 * FLOAT_SIZE, True):
            return False
        info.uni_lm_scales_or_time = GL.glGetUniformLocation(program, b"time")
        if info.uni_lm_scales_or_time != -1:
            GL.glUniform1f(info.uni_lm_scales_or_time, 0.0)
        info.uni_vblend = GL.glGetUniformLocation(program, b"v_blend")
        if info.uni_vblend != -1:
            GL.glUniform4f(info.uni_vblend, 0, 0, 0, 0)
        return True

    def init_shader_3d(self, info: Any, vertex: str, fragment: str) -> bool:
        shaders = self._start_shader(info, (VERTEX_COMMON_3D, vertex), (FRAGMENT_COMMON_3D,
                                                                        fragment),
                                     "initShader3D")
        if shaders is None:
            return False
        program = self.create_shader_program(shaders)
        if program == 0:
            return False
        self.state.use_program(program)
        if not (self._bind_block(program, "uniCommon", BINDING_UNICOMMON, 8 * FLOAT_SIZE, True)
                and self._bind_block(program, "uni3D", BINDING_UNI3D, 40 * FLOAT_SIZE, True,
                                     "         driver says {0}, we expect {1}\n")
                # only the lightmapped shaders have uniLights
                and self._bind_block(program, "uniLights", BINDING_UNILIGHTS, 260 * FLOAT_SIZE,
                                     False,
                                     "         OpenGL says {0}, we say {1}\n")):
            return False
        # the texture in unit 0, the four lightmaps in units 1 to 4
        location = GL.glGetUniformLocation(program, b"tex")
        if location != -1:
            GL.glUniform1i(location, 0)
        for i in range(4):
            location = GL.glGetUniformLocation(program, f"lightmap{i}".encode())
            if location != -1:
                GL.glUniform1i(location, i + 1)
        location = GL.glGetUniformLocation(program, b"lmScales")
        if location != -1:
            info.lm_scales[0] = hmm.vec4(1.0, 1.0, 1.0, 1.0)
            for i in range(1, 4):
                info.lm_scales[i] = hmm.vec4(0.0, 0.0, 0.0, 0.0)
            GL.glUniform4fv(location, 4, info.lm_scales.reshape(16))
        info.program = program
        for shader in shaders:
            GL.glDeleteShader(shader)  # not needed once linked
        return True

    def init_ubos(self) -> None:
        """The uniform buffers, with their first values (the matrices are set
        before they are used)."""
        state = self.state
        common = state.uni_common
        common[local.UNI_COMMON_GAMMA] = 1.0 / self.cvars.vid_gamma.value
        common[local.UNI_COMMON_INTENSITY] = self.cvars.gl3_intensity.value
        common[local.UNI_COMMON_INTENSITY_2D] = self.cvars.gl3_intensity_2d.value
        common[4:8] = [1, 1, 1, 1]  # the colour
        state.uni_2d[local.UNI_2D_TRANSFORM:local.UNI_2D_TRANSFORM + 16] = hmm.matrix().flatten(order="F")
        uni3d = state.uni_3d
        uni3d[local.UNI_3D_PROJECTION_VIEW:local.UNI_3D_PROJECTION_VIEW + 16] = hmm.matrix().flatten(order="F")
        uni3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = local.IDENTITY.flatten(order="F")
        uni3d[local.UNI_3D_SCROLL] = 0.0
        uni3d[local.UNI_3D_TIME] = 0.0
        uni3d[local.UNI_3D_ALPHA] = 1.0
        # gl3_overbrightbits 0 is no scaling: times 1
        overbright = self.cvars.gl3_overbrightbits.value
        uni3d[local.UNI_3D_OVERBRIGHT_BITS] = 1.0 if overbright <= 0.0 else overbright
        uni3d[local.UNI_3D_PARTICLE_FADE_FACTOR] = self.cvars.gl3_particle_fade_factor.value
        uni3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB] = 1.0

        def make_buffer(data: Any, binding: int) -> int:
            buffer = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_UNIFORM_BUFFER, buffer)
            # the whole size (the port gave the C's sizeof as the count of floats)
            GL.glBufferData(GL.GL_UNIFORM_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
            GL.glBindBufferBase(GL.GL_UNIFORM_BUFFER, binding, buffer)
            return buffer

        state.ubo_common = make_buffer(state.uni_common, BINDING_UNICOMMON)
        state.ubo_2d = make_buffer(state.uni_2d, BINDING_UNI2D)
        state.ubo_3d = make_buffer(state.uni_3d, BINDING_UNI3D)
        state.ubo_lights = make_buffer(state.uni_lights, BINDING_UNILIGHTS)
        state.current_ubo = state.ubo_lights

    def _shader_table(self) -> list[tuple[str, str, str, bool | None, str]]:
        """(the Shaders field, vertex, fragment, 2D: whether uniCommon is needed
        / 3D: None, what the warning says it is for)."""
        lightmapped = FRAGMENT_3D_LM_NO_COLOR if self.cvars.gl3_colorlight.value == 0.0 \
            else FRAGMENT_3D_LM
        particles = FRAGMENT_PARTICLES_SQUARE if self.cvars.gl3_particle_square.value != 0.0 \
            else FRAGMENT_PARTICLES
        return [
            ("two_d", VERTEX_2D, FRAGMENT_2D, True, "for textured 2D rendering"),
            ("two_d_tinted", VERTEX_2D, FRAGMENT_2D_TINTED, True, "for tinted 2D rendering"),
            ("two_d_color", VERTEX_2D_COLOR, FRAGMENT_2D_COLOR, True,
             "for color-only 2D rendering"),
            ("post_process", VERTEX_2D, FRAGMENT_2D_POSTPROCESS, False,
             "to render framebuffer object"),
            ("post_process_water", VERTEX_2D, FRAGMENT_2D_POSTPROCESS_WATER, False,
             "to render framebuffer object under water"),
            ("lightmapped", VERTEX_3D_LM, lightmapped, None,
             "for textured 3D rendering with lightmap"),
            ("translucent", VERTEX_3D, FRAGMENT_3D, None, "for rendering translucent 3D things"),
            ("color_only", VERTEX_3D, FRAGMENT_3D_COLOR, None, "for flat-colored 3D rendering"),
            ("turbulent", VERTEX_3D_WATER, FRAGMENT_3D_WATER, None, "for water rendering"),
            ("lightmapped_flow", VERTEX_3D_LM_FLOW, lightmapped, None,
             "for scrolling textured 3D rendering with lightmap"),
            ("translucent_flow", VERTEX_3D_FLOW, FRAGMENT_3D, None,
             "for scrolling textured translucent 3D rendering"),
            ("sky", VERTEX_3D, FRAGMENT_3D_SKY, None, "for sky rendering"),
            ("sprite", VERTEX_3D, FRAGMENT_3D_SPRITE, None, "for sprite rendering"),
            ("sprite_alpha", VERTEX_3D, FRAGMENT_3D_SPRITE_ALPHA, None,
             "for alpha-tested sprite rendering"),
            ("alias", VERTEX_ALIAS, FRAGMENT_ALIAS, None, "for rendering textured models"),
            ("alias_color", VERTEX_ALIAS, FRAGMENT_ALIAS_COLOR, None,
             "for rendering flat-colored models"),
            ("particle", VERTEX_PARTICLES, particles, None, "for rendering particles"),
        ]

    def create_shaders(self) -> bool:
        state = self.state
        for field_name, vertex, fragment, common_required, purpose in self._shader_table():
            info = getattr(state.shaders, field_name)
            if common_required is None:
                made = self.init_shader_3d(info, vertex, fragment)
            else:
                made = self.init_shader_2d(info, vertex, fragment, common_required)
            if not made:
                self._warning(f"WARNING: Failed to create shader program {purpose}!\n")
                return False
        state.current_program = 0
        return True

    def init_shaders(self) -> bool:
        self.init_ubos()
        return self.create_shaders()

    def _delete_shaders(self) -> None:
        state = self.state
        for field_name, *_ in self._shader_table():
            info = getattr(state.shaders, field_name)
            if info.program != 0:
                GL.glDeleteProgram(info.program)
            info.program = 0
            info.uni_vblend = -1
            info.uni_lm_scales_or_time = -1

    def shutdown_shaders(self) -> None:
        self._delete_shaders()
        state = self.state
        GL.glDeleteBuffers(4, [state.ubo_common, state.ubo_2d, state.ubo_3d,
                               state.ubo_lights])
        state.ubo_common = state.ubo_2d = state.ubo_3d = state.ubo_lights = 0

    def recreate_shaders(self) -> bool:
        """The shaders again (not the uniform buffers)."""
        self._delete_shaders()
        return self.create_shaders()

    def _update_ubo(self, buffer: int, data: Any) -> None:
        state = self.state
        if state.current_ubo != buffer:
            state.current_ubo = buffer
            GL.glBindBuffer(GL.GL_UNIFORM_BUFFER, buffer)
        self.draw_stats.num_buffer_uniforms += 1
        GL.glBufferData(GL.GL_UNIFORM_BUFFER, len(data) * FLOAT_SIZE, data, GL.GL_DYNAMIC_DRAW)

    def update_ubo_common(self) -> None:
        state = self.state
        self._update_ubo(state.ubo_common, state.uni_common)

    def update_ubo_2d(self) -> None:
        state = self.state
        self._update_ubo(state.ubo_2d, state.uni_2d)

    def update_ubo_3d(self) -> None:
        state = self.state
        self._update_ubo(state.ubo_3d, state.uni_3d)

    def update_ubo_lights(self) -> None:
        state = self.state
        self._update_ubo(state.ubo_lights, state.uni_lights)

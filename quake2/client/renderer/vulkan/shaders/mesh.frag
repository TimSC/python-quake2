#version 450
// GL3's 3D colour: the texture brightened by the intensity, times the
// vertex colour, gamma corrected (alpha unchanged).

layout(push_constant) uniform Mesh {
    mat4 transform;
    float gamma;
    float intensity;
    float alpha_cutoff;
    float color_limit;
    vec4 surface;  // x: 1 for warped water, y: the time, z: the scroll, w: 1 to ignore texel alpha
} mesh;

layout(set = 0, binding = 0) uniform sampler2D picture;

layout(location = 0) in vec2 frag_texcoord;
layout(location = 1) in vec4 frag_color;

layout(location = 0) out vec4 out_color;

void main() {
    vec2 coord = frag_texcoord;
    if (mesh.surface.x != 0.0) {
        // GL3's water: texel coordinates, rippled, then in 64-texel tiles
        coord.s += sin(frag_texcoord.t * 0.125 + mesh.surface.y) * 4.0 + mesh.surface.z;
        coord.t += sin(frag_texcoord.s * 0.125 + mesh.surface.y) * 4.0;
        coord *= 1.0 / 64.0;
    } else {
        coord.s += mesh.surface.z;  // flowing surfaces
    }
    vec4 texel = texture(picture, coord);
    if (mesh.surface.w != 0.0) {
        texel.a = 1.0;  // Q2RTX's model skins keep roughness in their alpha
    }
    texel.rgb *= mesh.intensity;
    texel *= min(vec4(mesh.color_limit), frag_color);
    if (texel.a <= mesh.alpha_cutoff) {
        discard;
    }
    out_color = vec4(pow(texel.rgb, vec3(mesh.gamma)), texel.a);
}

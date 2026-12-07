#version 450
// The 3D raster drawing over the traced view: models, sprites, beams and
// particles, in world coordinates.

layout(push_constant) uniform Mesh {
    mat4 transform;  // projection, view and model
    float gamma;
    float intensity;
    float alpha_cutoff;  // discarded at or below (0: none)
    float color_limit;   // GL3's models clamp their light at 1.5
    vec4 surface;  // x: 1 for warped water, y: the time, z: the scroll
} mesh;

layout(location = 0) in vec3 position;
layout(location = 1) in vec2 texcoord;
layout(location = 2) in vec4 color;

layout(location = 0) out vec2 frag_texcoord;
layout(location = 1) out vec4 frag_color;

void main() {
    frag_texcoord = texcoord;
    frag_color = color;
    gl_Position = mesh.transform * vec4(position, 1.0);
}

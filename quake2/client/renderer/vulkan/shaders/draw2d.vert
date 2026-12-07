#version 450
// The 2D drawing: quads in the window's pixels (top left origin), textured and tinted.

layout(push_constant) uniform Draw2D {
    vec2 scale;      // 2 / the target's size
    float gamma;     // 1 / vid_gamma
    float intensity; // the UI's brightness
} draw;

layout(location = 0) in vec2 position;
layout(location = 1) in vec2 texcoord;
layout(location = 2) in vec4 color;

layout(location = 0) out vec2 frag_texcoord;
layout(location = 1) out vec4 frag_color;

void main() {
    frag_texcoord = texcoord;
    frag_color = color;
    gl_Position = vec4(position * draw.scale - 1.0, 0.0, 1.0);
}

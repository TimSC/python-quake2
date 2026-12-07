#version 450
// The 3D view under water, drawn off screen, warped into its place in the
// frame with the screen blend mixed in: GL3's underwater post-processing
// shader. No gamma or intensity: the view was drawn with them.

layout(push_constant) uniform Warp {
    vec2 scale;      // draw2d.vert's
    float gamma;
    float intensity;
    vec4 coords;     // the view's texture coordinates: s1 t1 s2 t2
    vec4 blend;      // the screen blend (refdef.blend)
    float time;      // refdef.time
} warp;

layout(set = 0, binding = 0) uniform sampler2D view;

layout(location = 0) in vec2 frag_texcoord;
layout(location = 1) in vec4 frag_color;

layout(location = 0) out vec4 out_color;

const float PI = 3.14159265358979323846;

void main() {
    // GL3's coordinates: 0 to 1 over the view, with y up (its framebuffer
    // object's texture is drawn bottom up)
    vec2 uv = (frag_texcoord - warp.coords.xy) / (warp.coords.zw - warp.coords.xy);
    uv.y = 1.0 - uv.y;

    float sx = 1.0 - abs(0.5 - uv.x) * 2.0;
    float sy = 1.0 - abs(0.5 - uv.y) * 2.0;
    float x_shift = 2.0 * warp.time + uv.y * PI * 10.0;
    float y_shift = 2.0 * warp.time + uv.x * PI * 10.0;
    uv += vec2(sin(x_shift) * sx, sin(y_shift) * sy) * 0.00666;
    uv = clamp(uv, vec2(0.0), vec2(1.0));

    uv.y = 1.0 - uv.y;
    vec4 color = texture(view, mix(warp.coords.xy, warp.coords.zw, uv));
    color.rgb = warp.blend.a * warp.blend.rgb + (1.0 - warp.blend.a) * color.rgb;
    out_color = vec4(color.rgb, 1.0);
}

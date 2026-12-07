#version 450
// The 2D drawing's colour: the texture times the tint, brightened and
// gamma corrected as GL3's 2D shader does (alpha unchanged).

layout(push_constant) uniform Draw2D {
    vec2 scale;
    float gamma;
    float intensity;
} draw;

layout(set = 0, binding = 0) uniform sampler2D picture;

layout(location = 0) in vec2 frag_texcoord;
layout(location = 1) in vec4 frag_color;

layout(location = 0) out vec4 out_color;

void main() {
    vec4 texel = texture(picture, frag_texcoord) * frag_color;
    out_color = vec4(pow(texel.rgb * draw.intensity, vec3(draw.gamma)), texel.a);
}

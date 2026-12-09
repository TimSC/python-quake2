#version 450
// The depth of each traced pixel's hit, as the mesh projection gives it:
// the trace stores the distance along the normalized ray, which is
// forward * |forward + right * x * tan_x - up * y * tan_y| from the view.

layout(push_constant) uniform DepthFill {
    vec4 view;   // the viewport: x, y, width, height in pixels
    vec4 trace;  // the trace's width and height, tan(fov_x / 2), tan(fov_y / 2)
    vec4 depth;  // near, far, and the checkerboard's field swap (-1: none)
} fill;

struct SurfaceSample {
    vec4 lighting;
    vec4 normal_distance;  // w: the hit's distance, negative for the sky
    vec4 color;
    vec4 emission;
};

layout(std430, set = 0, binding = 0) readonly buffer History {
    SurfaceSample history[];
};

void main() {
    vec2 position = (gl_FragCoord.xy - fill.view.xy) / fill.view.zw;
    uvec2 size = uvec2(fill.trace.xy);
    uvec2 pixel = min(uvec2(position * fill.trace.xy), size - 1u);
    if (fill.depth.z >= 0.0) {
        // The denoiser's checkerboard keeps each field in its own half of
        // the frame (world.comp's flat_to_checker).
        bool even = (pixel.x & 1u) == (pixel.y & 1u);
        bool left = even != (fill.depth.z != 0.0);
        pixel.x = pixel.x / 2u + (left ? 0u : size.x / 2u);
    }
    float distance = history[pixel.y * size.x + pixel.x].normal_distance.w;
    if (distance < 0.0) {
        gl_FragDepth = 1.0;
        return;
    }
    vec2 screen = (2.0 * position - 1.0) * fill.trace.zw;
    float forward = distance / sqrt(1.0 + dot(screen, screen));
    float near = fill.depth.x, far = fill.depth.y;
    forward = max(forward, near);
    gl_FragDepth = clamp(far * (forward - near) / (forward * (far - near)), 0.0, 1.0);
}

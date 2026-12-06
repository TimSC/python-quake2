"""What gl1 and gl3 have in common as methods: mixins of both renderer
classes (``Gl1Renderer``, ``Gl3Renderer``), for the code Yamagi has twice,
once in each renderer's C. Where the two differ, the renderer overrides a
small hook, or sets a class attribute (the C's names in its messages).

The shared code that needs no renderer (the caches, the lighting, the warps,
the file formats) is in the modules next to this package.
"""

# ![](images/tweak-icon.png) Sculpt Help

Shortcut: {{ site.data.keymaps.tweak_tool }}

Quick Shortcut: {{ site.data.keymaps.tweak_quick }}


The Sculpt tool allows you to easily adjust vertex positions with a brush.

![](images/help_tweak.png)

## Transforming


| :--- | :--- | :--- |
| {{ site.data.keymaps.brush }}          | : | tweak all vertices within brush |
| {{ site.data.keymaps.brush_alt }}      | : | tweak only selected vertices within brush |

## Changing Brush Options


| :--- | :--- | :--- |
| {{ site.data.keymaps.brush_radius }}   | : | adjust brush size |
| {{ site.data.keymaps.brush_strength }} | : | adjust brush strength |
| {{ site.data.keymaps.brush_falloff }}  | : | adjust brush falloff |

These options can also be stored as presets in the Brush Options panel. 

To quickly switch between presets, use the {{ site.data.keymaps.pie_menu_alt0 }} pie menu. 

## Masking

Sculpt has several options to control which vertices are or are not moved.
Each option is below, along with setting and description.

### Boundary


| :--- | :--- | :--- |
| Exclude  | : | Move vertices not along boundary |
| Slide    | : | Move vertices along boundary, but move them by sliding along boundary |
| Include  | : | Move all vertices within brush, regardless of being along boundary |

### Symmetry


| :--- | :--- | :--- |
| Exclude  | : | Move vertices not along symmetry plane |
| Slide    | : | Move vertices along symmetry plane, but move them by sliding along symmetry plane |
| Include  | : | Move all vertices within brush, regardless of being along symmetry plane |

### Hidden


| :--- | :--- | :--- |
| Exclude  | : | Move only visible vertices |
| Include  | : | Move all vertices within brush, regardless of visibility |

### Selected


| :--- | :--- | :--- |
| Exclude  | : | Move only unselected vertices |
| Only     | : | Move only selected vertices |
| All      | : | Move all vertices within brush, regardless of selection |


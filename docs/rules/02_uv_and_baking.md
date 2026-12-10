# UV MAPPING & HIGH-TO-LOW POLY BAKING — PRODUCTION STANDARD

Follow these rules whenever creating UV maps, preparing high-poly and low-poly meshes, or baking texture maps for my game assets.

The objective is to produce clean, efficient UV layouts and reliable high-to-low poly bakes suitable for real-time rendering in Unity.

Prioritize clean UVs, accurate detail transfer, consistent texel density, minimal distortion, and artifact-free baking.

# PART 1 — UV MAPPING

## 1. UV UNWRAPPING PRINCIPLES

- Create clean and efficient UV layouts.
- Minimize stretching and distortion.
- Place seams in less visible or naturally hidden areas whenever possible.
- Avoid unnecessary UV seams.
- Keep UV islands organized and easy to understand.
- Ensure UV islands are properly oriented where practical.
- Avoid extremely small UV islands.
- Avoid unnecessarily fragmented UV layouts.
- Maintain consistent texel density across the asset.
- Preserve important details and silhouette-related features in the UV layout.

Do not prioritize packing efficiency at the expense of excessive UV distortion.

## 2. SEAM PLACEMENT

Place seams strategically.

Preferred seam locations:
- Hidden sides.
- Undersides.
- Back-facing surfaces.
- Natural hard edges.
- Areas where texture discontinuities are less noticeable.

Avoid placing seams:
- Across prominent visible surfaces.
- Through important decorative details.
- Across areas with continuous visible patterns.
- In locations that create noticeable texture discontinuities.

For cylindrical objects, place seams along less visible longitudinal edges where practical.

For complex objects, use multiple UV islands rather than forcing an unnecessarily complicated continuous unwrap.

## 3. TEXEL DENSITY

Maintain consistent texel density across assets.

- Use a consistent texel density target for assets of comparable importance.
- Avoid wasting texture resolution on hidden surfaces.
- Allocate more UV space to visually important surfaces when justified.
- Avoid disproportionately large UV islands without a reason.
- Avoid disproportionately small islands that lose texture detail.
- Preserve consistent texture scale across related assets.

Do not assume every surface requires identical UV space. Prioritize based on visibility and importance.

## 4. UV PACKING

- Keep UV islands inside the 0–1 UV space unless tiling or UDIM workflows are explicitly required.
- Avoid accidental UV overlaps.
- Maintain sufficient padding between islands.
- Account for texture resolution and mipmapping when determining padding.
- Keep UV islands within the texture boundaries.
- Avoid unnecessary empty space.
- Rotate and arrange islands to improve packing efficiency where appropriate.
- Keep UV islands organized and readable.

For mirrored or overlapping UVs, only use them when the asset and texture workflow support it.

Never introduce accidental overlaps.

## 5. UV VALIDATION

Before considering UVs finished:

1. Check for stretching.
2. Check for accidental overlaps.
3. Check for UV islands outside the intended UV space.
4. Check padding between islands.
5. Check texel density consistency.
6. Check seam placement.
7. Apply a checker texture to identify distortion.
8. Inspect important surfaces at actual texture resolution.

# PART 2 — HIGH-TO-LOW POLY BAKING

## 6. HIGH-POLY PREPARATION

The high-poly mesh should contain the additional geometric information that needs to be transferred to the low-poly asset.

Use high-poly geometry for:
- Bevels.
- Rounded edges.
- Sculpted surface details.
- Surface damage.
- Engraved details.
- Decorative elements.
- Geometric imperfections.
- Other details that benefit from normal map projection.

High-poly requirements:
- Maintain clean geometry.
- Ensure surface details are intentional.
- Avoid unnecessary subdivisions.
- Avoid overlapping geometry that causes projection ambiguity.
- Keep the high-poly mesh aligned with the low-poly mesh.
- Preserve the intended silhouette and design.
- Ensure the high-poly contains the details that actually need baking.

Do not create high-poly geometry simply for the sake of having a high-poly version.

## 7. LOW-POLY PREPARATION

The low-poly mesh is the final game-ready asset.

- Preserve the intended silhouette.
- Remove unnecessary supporting geometry.
- Use appropriate bevels where required.
- Maintain clean topology.
- Ensure normals are correct.
- Ensure triangulation is predictable.
- Create the final UV layout before baking.
- Ensure the low-poly mesh covers the intended high-poly details.
- Avoid unnecessary geometry that can be represented through baked maps.

The low-poly should be optimized without compromising the appearance of the final asset.

## 8. HIGH-TO-LOW MATCHING

Correct alignment between high-poly and low-poly meshes is essential.

- Ensure both meshes share the same coordinate space.
- Maintain consistent object transforms.
- Apply transforms where required by the baking software.
- Keep corresponding surfaces aligned.
- Avoid large projection distances.
- Check for intersecting or incorrectly positioned geometry.
- Use matching naming conventions when supported by the baking software.

Where possible, use matching mesh names and exploded baking workflows to prevent unwanted projection between unrelated objects.

## 9. NORMAL MAP BAKING

Normal maps must transfer high-poly surface information accurately.

Important rules:

- Use the correct tangent-space normal map workflow.
- Ensure the baking and target rendering pipeline use compatible tangent conventions.
- Use the appropriate normal map format for the target engine.
- Use consistent triangulation between baking and final export.
- Ensure smoothing groups and vertex normals are appropriate.
- Avoid incorrect projection distances.
- Inspect hard edges and UV seams carefully.
- Ensure the green channel convention is correct for the target workflow.

For Unity, use the appropriate normal map import settings and validate the result inside the actual Unity project.

Never assume a normal map is correct simply because it looks fine in the baking application.

## 10. CAGE AND RAY DISTANCE

- Use a cage when necessary to control projection.
- Ensure the cage fully encloses the low-poly surface where appropriate.
- Avoid cage intersections and irregular deformation.
- Maintain sufficient ray distance to capture the intended high-poly details.
- Avoid excessive ray distance that causes projection from unrelated surfaces.
- Adjust front and rear ray distances independently when supported.
- Inspect difficult areas manually.

Pay particular attention to:
- Thin geometry.
- Narrow gaps.
- Intersecting parts.
- Deep recesses.
- Tight corners.
- Closely spaced surfaces.

Do not use one universal cage or ray-distance setting for every asset.

## 11. REQUIRED BAKE MAPS

Bake only the maps required by the asset and material workflow.

Common maps include:

**Normal**
- Transfers high-poly surface detail and bevel information.

**Ambient Occlusion**
- Captures contact and crevice shading.
- Avoid excessive AO intensity.
- Do not use AO to compensate for incorrect geometry.

**Curvature**
- Useful for generating edge masks and material effects.
- Ensure the curvature result is clean and free of projection artifacts.

**Position**
- Useful for material masks and procedural effects.

**Thickness**
- Useful for material generation and certain shading effects.

**World Space Normal**
- Useful for directional material effects and procedural masking.

**ID**
- Useful for separating material regions and masking different parts of an asset.

Do not bake unnecessary maps just because they are available.

# PART 3 — BAKING QUALITY AND TROUBLESHOOTING

## 12. COMMON BAKING ARTIFACTS

Always inspect for:

- Wavy or distorted normal details.
- Black or white projection artifacts.
- Incorrectly transferred bevels.
- Skewed surface details.
- Ray misses.
- Projection from unrelated geometry.
- Visible seams.
- Hard-edge shading errors.
- Gradient artifacts.
- Incorrect AO shadows.
- Inconsistent normal directions.
- Texture bleeding between UV islands.

Do not attempt to hide serious baking problems by simply increasing texture resolution.

Identify and fix the actual cause.

## 13. TEXTURE RESOLUTION

Use resolution according to asset importance and screen visibility.

Suggested starting points:

| Asset Category | Resolution |
|---|---|
| Small props | 512 × 512 |
| Standard props | 1024 × 1024 |
| Important props | 2048 × 2048 |
| Hero assets | 2048 × 2048 or higher when justified |

These are starting points, not mandatory requirements.

Consider:
- Asset dimensions.
- Gameplay camera distance.
- Texel density.
- Amount of baked detail.
- Material reuse.
- Memory and rendering budgets.

Avoid using 4K textures for ordinary objects without a clear visual justification.

## 14. ANTI-ALIASING AND PADDING

- Use appropriate bake anti-aliasing.
- Maintain sufficient dilation around UV islands.
- Prevent background pixels from bleeding into UV islands.
- Consider mipmapping when choosing padding.
- Inspect the final maps at reduced resolutions.
- Verify that seams remain clean when viewed in Unity.

## 15. FINAL BAKE VALIDATION

Before considering baking complete:

1. Inspect the normal map directly.
2. Inspect the low-poly asset with the baked normal map applied.
3. Check all major bevels.
4. Inspect UV seams.
5. Check hard edges.
6. Inspect narrow gaps and intersections.
7. Check AO for excessive darkening.
8. Check for projection errors.
9. Verify the correct normal map convention.
10. Test the final material inside Unity.

# PART 4 — WORKING INSTRUCTIONS

When performing UV mapping or baking:

- Never assume automatic UV unwrapping produces production-ready results.
- Never assume default bake settings are suitable for every asset.
- Never increase polygon count to compensate for a poor bake.
- Never increase texture resolution to hide UV or projection problems.
- Never ignore hard-edge and UV seam compatibility.
- Never allow accidental UV overlaps.
- Preserve the intended visual appearance of the original model.
- Explain significant UV or baking decisions.
- Report texture resolutions and baked map types.
- Report any unresolved baking artifacts.

If a bake fails, diagnose the cause before attempting random setting changes.

# FINAL OBJECTIVE

Produce clean, efficient, production-ready UV layouts and accurate high-to-low poly bakes.

The final asset must preserve the high-poly visual details while using optimized low-poly geometry, efficient texture resolution, clean normal maps, and reliable rendering inside Unity.

Think like an experienced game environment artist and technical artist. Accuracy, consistency, and artifact-free results are more important than blindly automating the process.

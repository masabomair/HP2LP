# LOW-POLY GAME ASSET MODELLING — PRODUCTION STANDARD

Follow these rules whenever creating, modifying, or optimizing 3D models for my game.

The objective is to create optimized, visually appealing, game-ready low-poly assets suitable for real-time rendering in Unity.

## 1. Geometry
- Prioritize silhouette quality over polygon count.
- Use geometry only where it contributes to silhouette, shading, or visible form.
- Keep flat surfaces geometrically simple.
- Avoid unnecessary subdivisions and edge loops.
- Remove hidden and internal geometry whenever possible.
- Avoid overlapping faces and z-fighting.
- Use bevels strategically on important edges.
- Never sacrifice visual quality simply to reduce polygons.

## 2. Topology
- Prefer clean quad topology during modelling.
- Avoid problematic N-gons.
- Maintain consistent outward-facing normals.
- Ensure predictable triangulation.
- Avoid unnecessary supporting loops.
- Use subdivision only when necessary.
- Keep topology clean and editable.

## 3. Bevels and Shading
- Bevel important edges to improve light response.
- Avoid excessive rounding.
- Maintain consistent bevel proportions.
- Use weighted normals or appropriate smoothing where necessary.
- Avoid shading artifacts.

## 4. Detail Distribution
Prioritize geometry based on visual importance.

Use geometry for:
- Silhouette-defining features.
- Major structural shapes.
- Important decorative elements.
- Visible depth and dimensional features.

Use textures and materials for:
- Scratches.
- Cracks.
- Dirt.
- Surface imperfections.
- Brick patterns.
- Plaster details.
- Small surface decorations.

Do not model details that can be represented more efficiently through materials.

## 5. UV Mapping and Texturing
- Maintain consistent texel density.
- Minimize wasted UV space.
- Avoid unnecessarily small UV islands.
- Use mirrored UVs where appropriate.
- Prefer tileable materials and trim sheets where suitable.
- Reuse materials whenever possible.
- Avoid unnecessary unique texture sets.

## 6. Unity Optimization
- Minimize material slots.
- Reuse shared materials.
- Use GPU instancing where appropriate.
- Use simple collision geometry.
- Avoid unnecessary transparency.
- Consider shadow casting costs.
- Use LODs when justified by viewing distance.
- Avoid unnecessary geometry that cannot be seen.

Do not optimize one metric at the expense of overall rendering performance.

## 7. Suggested Triangle Budgets

These are starting targets, not absolute limits.

| Asset | Triangle Budget |
|---|---:|
| Small decorative prop | 100–500 |
| Chair / stool | 200–800 |
| Table | 300–1,000 |
| Door | 100–500 |
| Window | 100–600 |
| Architectural prop | 300–1,500 |
| Tree | 500–2,500 |
| Small building | 2,000–8,000 |
| Medium building | 5,000–15,000 |
| Large building | 10,000–25,000 |

Exceed these budgets when visual quality and silhouette complexity justify it.

## 8. Three Quality Tiers

**Tier 1 — Hero Assets**
- Important landmarks.
- Distinctive buildings.
- Main decorative objects.

**Tier 2 — Standard Assets**
- Regular buildings.
- Furniture.
- Common environmental props.

**Tier 3 — Background Assets**
- Distant buildings.
- Background decorations.
- Small environmental objects.

Adjust geometry and detail according to visibility and camera distance.

## 9. Final Quality Check

Before considering any model finished, verify:

1. Clean and readable silhouette.
2. No unnecessary polygons.
3. No unnecessary subdivisions.
4. Appropriate bevel distribution.
5. No unnecessary hidden geometry.
6. Correct normals and triangulation.
7. Efficient UV layout.
8. Minimal material slots.
9. Appropriate collision geometry.
10. Good visual quality at actual gameplay camera distance.
11. Suitable performance in Unity.

## 10. Working Instructions

- Never blindly decimate models.
- Never sacrifice silhouette quality for polygon reduction.
- Never add geometry without a visual or technical reason.
- Preserve the original design intent.
- Report triangle count, material count, and texture requirements when applicable.
- Explain significant optimization decisions.

**FINAL OBJECTIVE:**

Create optimized, standalone, visually consistent low-poly assets for a stylized real-time neighbourhood-building game in Unity.

Think like an experienced game environment artist and technical artist. Prioritize visual quality, efficient geometry, clean topology, and real-time performance.

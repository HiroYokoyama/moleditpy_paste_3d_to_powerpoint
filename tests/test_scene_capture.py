"""Scene capture against real VTK actors (no render window needed)."""

from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
vtk = pytest.importorskip("vtk")

from paste_3d_to_powerpoint import scene_capture  # noqa: E402


class FakePlotter:
    """The two things capture_scene uses from a pyvista Plotter."""

    def __init__(self, actors, parallel=True):
        cam = vtk.vtkCamera()
        cam.SetPosition(0, 0, 10)
        cam.SetFocalPoint(0, 0, 0)
        cam.SetViewUp(0, 1, 0)
        cam.SetParallelProjection(parallel)
        cam.SetParallelScale(5.0)
        self.renderer = SimpleNamespace(
            actors=dict(actors), GetActiveCamera=lambda: cam, GetSize=lambda: (400, 400)
        )


def _actor(source, color=(0.2, 0.4, 0.6), opacity=1.0, rep=2, line_width=1.0):
    source.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(source.GetOutput())
    mapper.ScalarVisibilityOff()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    prop = actor.GetProperty()
    prop.SetColor(*color)
    prop.SetOpacity(opacity)
    prop.SetRepresentation(rep)
    prop.SetLineWidth(line_width)
    return actor


def test_flat_colored_surface_keeps_color_and_opacity():
    actor = _actor(vtk.vtkSphereSource(), color=(1.0, 0.0, 0.0), opacity=0.4)
    scene = scene_capture.capture_scene(FakePlotter({"s": actor}))
    (prim,) = scene.primitives
    assert list(prim.color) == pytest.approx([1.0, 0.0, 0.0, 0.4])
    assert prim.indices.shape[1] == 3 and len(prim.positions) == len(prim.normals)
    assert scene.fov_deg == 10.0


def test_point_colors_split_into_flat_groups():
    """Glyph atoms: one mesh with per-point colors -> one material per element."""
    a = vtk.vtkSphereSource()
    a.SetCenter(-2, 0, 0)
    b = vtk.vtkSphereSource()
    b.SetCenter(2, 0, 0)
    app = vtk.vtkAppendPolyData()
    app.AddInputConnection(a.GetOutputPort())
    app.AddInputConnection(b.GetOutputPort())
    app.Update()
    poly = app.GetOutput()
    n = poly.GetNumberOfPoints()
    colors = vtk.vtkUnsignedCharArray()
    colors.SetName("colors")
    colors.SetNumberOfComponents(3)
    for i in range(n):
        colors.InsertNextTuple((255, 0, 0) if i < n // 2 else (0, 0, 255))
    poly.GetPointData().SetScalars(colors)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    mapper.SetColorModeToDirectScalars()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    scene = scene_capture.capture_scene(FakePlotter({"atoms": actor}))
    got = sorted(tuple(np.round(p.color, 3)) for p in scene.primitives)
    assert got == [(0.0, 0.0, 1.0, 1.0), (1.0, 0.0, 0.0, 1.0)]
    assert all(p.vertex_colors is None for p in scene.primitives)


def test_color_mapped_surface_keeps_vertex_colors():
    """An isosurface painted through a lookup table cannot be split into flat groups."""
    sphere = vtk.vtkSphereSource()
    sphere.SetThetaResolution(32)
    sphere.SetPhiResolution(32)
    elev = vtk.vtkElevationFilter()
    elev.SetInputConnection(sphere.GetOutputPort())
    elev.SetLowPoint(0, -0.5, 0)
    elev.SetHighPoint(0, 0.5, 0)
    elev.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(elev.GetOutput())
    mapper.SetScalarRange(0, 1)
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    (prim,) = scene_capture.capture_scene(FakePlotter({"iso": actor})).primitives
    assert prim.vertex_colors is not None and prim.vertex_colors.shape == (
        len(prim.positions),
        4,
    )
    assert len(np.unique(prim.vertex_colors, axis=0)) > scene_capture.MAX_COLOR_GROUPS


def _elevation_actor():
    """A sphere colored by height through a lookup table, set up like PyVista does."""
    sphere = vtk.vtkSphereSource()
    sphere.SetThetaResolution(32)
    sphere.SetPhiResolution(32)
    elev = vtk.vtkElevationFilter()
    elev.SetInputConnection(sphere.GetOutputPort())
    elev.SetLowPoint(0, -0.5, 0)
    elev.SetHighPoint(0, 0.5, 0)
    elev.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(elev.GetOutput())
    mapper.SetScalarRange(0, 1)
    mapper.InterpolateScalarsBeforeMappingOn()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.5, 0.5, 0.5)
    return actor


def test_color_map_survives_interpolate_before_map():
    """PyVista switches this flag on for every mesh; VTK then maps through a
    texture, MapScalars returns None, and the surface came out in one flat color."""
    actor = _elevation_actor()
    (prim,) = scene_capture.capture_scene(FakePlotter({"iso": actor})).primitives
    assert prim.vertex_colors is not None
    assert len(prim.vertex_colors) == len(prim.positions)
    low = prim.vertex_colors[prim.positions[:, 1].argmin()]
    high = prim.vertex_colors[prim.positions[:, 1].argmax()]
    # VTK's default table runs from red (low) to blue (high).
    assert low[0] > 200 and low[2] < 50
    assert high[2] > 200 and high[0] < 50
    # The 3D view keeps drawing the way it did.
    assert actor.GetMapper().GetInterpolateScalarsBeforeMapping() == 1


def test_interpolate_before_map_is_restored_after_an_error():
    class BrokenMapper:
        flag = 1

        def GetScalarVisibility(self):
            return True

        def GetInterpolateScalarsBeforeMapping(self):
            return self.flag

        def SetInterpolateScalarsBeforeMapping(self, value):
            self.flag = value

        def MapScalars(self, *_args):
            assert self.flag == 0
            raise RuntimeError("no colors")

    mapper = BrokenMapper()
    with pytest.raises(RuntimeError):
        scene_capture._attach_mapped_colors(
            SimpleNamespace(GetMapper=lambda: mapper), vtk.vtkPolyData()
        )
    assert mapper.flag == 1


def test_lookup_table_opacity_and_nan_color_are_kept():
    actor = _elevation_actor()
    mapper = actor.GetMapper()
    scalars = mapper.GetInput().GetPointData().GetScalars()
    # The point on top gets no value; the lower half of the table is see-through.
    ys = [mapper.GetInput().GetPoint(i)[1] for i in range(scalars.GetNumberOfTuples())]
    scalars.SetValue(int(np.argmax(ys)), float("nan"))
    table = vtk.vtkLookupTable()
    table.SetNumberOfTableValues(256)
    table.SetTableRange(0, 1)
    for i in range(256):
        table.SetTableValue(i, i / 255.0, 0.0, 0.0, 0.25 if i < 128 else 1.0)
    table.SetNanColor(1.0, 0.0, 1.0, 1.0)
    mapper.SetLookupTable(table)
    (prim,) = scene_capture.capture_scene(FakePlotter({"iso": actor})).primitives
    rgba = prim.vertex_colors
    assert set(np.unique(rgba[:, 3])) == {64, 255}
    assert tuple(rgba[prim.positions[:, 1].argmax()]) == (255, 0, 255, 255)
    assert prim.is_transparent


@pytest.mark.parametrize("scalars", ["point", "cell", "uint8", "rgb"])
def test_colors_of_a_pyvista_mesh(scalars):
    """The mapper add_mesh(..., scalars=, cmap=) uses, with PyVista's defaults."""
    pv = pytest.importorskip("pyvista")
    mesh = pv.Sphere()
    above = mesh.points[:, 2] > 0
    options = {"cmap": "bwr"}
    if scalars == "point":
        values = mesh.points[:, 2].copy()
    elif scalars == "cell":
        values = (mesh.cell_centers().points[:, 2] > 0).astype(float)
    elif scalars == "uint8":
        values = above.astype(np.uint8)
    else:
        values = np.zeros((mesh.n_points, 3), np.uint8)
        values[above, 0] = 255
        values[~above, 2] = 255
        options = {"rgb": True}
    mapper = pv.DataSetMapper(mesh)
    mapper.set_scalars(values, "v", **options)
    mapper.Update()  # the first render of the 3D view does this
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.0, 1.0, 0.0)
    flag = mapper.GetInterpolateScalarsBeforeMapping()
    # Bottom to top is up on the screen, so the poles can be told apart.
    plotter = FakePlotter({"mesh": actor})
    plotter.renderer.GetActiveCamera().SetPosition(10, 0, 0)
    plotter.renderer.GetActiveCamera().SetViewUp(0, 0, 1)
    prims = scene_capture.capture_scene(plotter).primitives
    assert mapper.GetInterpolateScalarsBeforeMapping() == flag

    def color_at(pick):
        prim = pick(prims, key=lambda p: pick(p.positions[:, 1]))
        if prim.vertex_colors is None:
            return np.array(prim.color) * 255
        values = prim.positions[:, 1]
        return prim.vertex_colors[list(values).index(pick(values))]

    bottom, top = color_at(min), color_at(max)
    assert bottom[2] > 200 and bottom[0] < 50 and bottom[1] < 50
    assert top[0] > 200 and top[2] < 50 and top[1] < 50


def test_lines_become_tubes_scaled_to_screen_width():
    line = vtk.vtkLineSource()
    line.SetPoint1(-1, 0, 0)
    line.SetPoint2(1, 0, 0)
    actor = _actor(line, line_width=4.0)
    plotter = FakePlotter({"cell_line": actor})
    (prim,) = scene_capture.capture_scene(plotter).primitives
    radius = np.abs(prim.positions[:, 1:]).max()
    # 4 px at 10 world units per 400 px -> 0.05 radius
    assert radius == pytest.approx(
        scene_capture.world_per_pixel(plotter) * 2.0, rel=0.05
    )


def test_geometry_is_rotated_into_the_camera_frame_and_centered():
    cube = vtk.vtkCubeSource()
    cube.SetXLength(4)
    cube.SetYLength(1)
    cube.SetZLength(1)
    cube.SetCenter(5, 5, 5)
    plotter = FakePlotter({"c": _actor(cube)})
    cam = plotter.renderer.GetActiveCamera()
    # Look down -X with +Z up: world X becomes depth, world Z becomes screen up.
    cam.SetPosition(20, 5, 5)
    cam.SetFocalPoint(5, 5, 5)
    cam.SetViewUp(0, 0, 1)
    (prim,) = scene_capture.capture_scene(plotter).primitives
    lo, hi = prim.positions.min(axis=0), prim.positions.max(axis=0)
    assert (hi - lo) == pytest.approx([1.0, 1.0, 4.0])
    assert (lo + hi) / 2 == pytest.approx([0.0, 0.0, 0.0], abs=1e-9)


def test_hidden_points_and_2d_actors_are_skipped():
    hidden = _actor(vtk.vtkSphereSource())
    hidden.VisibilityOff()
    points = _actor(vtk.vtkSphereSource(), rep=0)
    text = vtk.vtkTextActor()
    shown = _actor(vtk.vtkSphereSource())
    scene = scene_capture.capture_scene(
        FakePlotter({"hidden": hidden, "points": points, "label": text, "shown": shown})
    )
    assert len(scene.primitives) == 1
    assert scene.skipped == ["points"]


def test_empty_view_raises():
    with pytest.raises(ValueError):
        scene_capture.capture_scene(FakePlotter({}))


def test_perspective_camera_keeps_its_view_angle():
    plotter = FakePlotter({"s": _actor(vtk.vtkSphereSource())}, parallel=False)
    plotter.renderer.GetActiveCamera().SetViewAngle(25.0)
    assert scene_capture.capture_scene(plotter).fov_deg == 25.0


def test_roughness_follows_specular_strength():
    prop = SimpleNamespace(GetInterpolation=lambda: 2, GetSpecular=lambda: 0.2)
    assert scene_capture._roughness_from_vtk(prop) == pytest.approx(0.55)
    pbr = SimpleNamespace(GetInterpolation=lambda: 3, GetRoughness=lambda: 0.3)
    assert scene_capture._roughness_from_vtk(pbr) == 0.3


def test_only_line_actors_are_marked_as_lines():
    line = vtk.vtkLineSource()
    scene = scene_capture.capture_scene(
        FakePlotter({"edge": _actor(line), "ball": _actor(vtk.vtkSphereSource())})
    )
    marks = sorted(bool(p.extras.get("line")) for p in scene.primitives)
    assert marks == [False, True]
    wire = _actor(vtk.vtkSphereSource(), rep=1)
    assert scene_capture.is_line_actor(wire)


def test_cell_colors_on_a_volume_dataset_are_kept():
    """A DataSetMapper over tetrahedra exports the surface faces; their colors
    used to be mapped on the volume cells, miscount, and fall back to flat gray."""
    src = vtk.vtkPointSource()
    src.SetNumberOfPoints(60)
    src.SetRadius(1.0)
    src.Update()
    tets = vtk.vtkDelaunay3D()
    tets.SetInputData(src.GetOutput())
    tets.Update()
    grid = tets.GetOutput()
    values = vtk.vtkFloatArray()
    values.SetName("v")
    for i in range(grid.GetNumberOfCells()):
        values.InsertNextValue(i % 2)
    grid.GetCellData().SetScalars(values)
    mapper = vtk.vtkDataSetMapper()
    mapper.SetInputData(grid)
    mapper.SetScalarRange(0, 1)
    mapper.SetScalarModeToUseCellData()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.5, 0.5, 0.5)
    prims = scene_capture.capture_scene(FakePlotter({"grid": actor})).primitives
    colors = {tuple(np.round(p.color, 3)) for p in prims}
    assert (0.5, 0.5, 0.5, 1.0) not in colors
    assert len(colors) == 2


def test_view_up_parallel_to_the_view_direction_stays_finite():
    plotter = FakePlotter({"s": _actor(vtk.vtkSphereSource())})
    cam = plotter.renderer.GetActiveCamera()
    cam.SetPosition(0, 0, 10)
    cam.SetFocalPoint(0, 0, 0)
    cam.SetViewUp(0, 0, 1)
    rot = scene_capture.camera_frame(plotter)
    assert np.isfinite(rot).all()
    assert rot @ rot.T == pytest.approx(np.eye(3))
    assert rot[2] == pytest.approx([0, 0, 1])  # back axis still points at the camera
    (prim,) = scene_capture.capture_scene(plotter).primitives
    assert np.isfinite(prim.positions).all()


def _molecule_actor():
    """Atoms drawn the way Large System Viewer draws them."""
    mol = vtk.vtkMolecule()
    a = mol.AppendAtom(6, 0.0, 0.0, 0.0)
    b = mol.AppendAtom(8, 1.2, 0.0, 0.0)
    mol.AppendBond(a, b, 2)
    mapper = vtk.vtkMoleculeMapper()
    mapper.SetInputData(mol)
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    return actor


def test_atoms_without_a_mesh_are_reported():
    """A vtkMolecule has no polygons; the caller must learn that atoms are missing."""
    box = _actor(vtk.vtkCubeSource())
    scene = scene_capture.capture_scene(
        FakePlotter({"box": box, "atoms": _molecule_actor()})
    )
    assert scene.atoms_left_out and scene.skipped == ["atoms"]
    assert not scene_capture.capture_scene(FakePlotter({"box": box})).atoms_left_out
    with pytest.raises(scene_capture.AtomsWithoutMeshError, match="Large System"):
        scene_capture.capture_scene(FakePlotter({"atoms": _molecule_actor()}))

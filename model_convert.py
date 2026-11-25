from pathlib import Path


def rhino_mesh(path):
    import rhino3dm as rhino

    document = rhino.File3dm.Read(str(path))
    if document is None:
        raise ValueError("无法读取 3DM 文件")
    positions, indices = [], []

    def append_mesh(mesh):
        if mesh is None:
            return
        offset = len(positions) // 3
        for vertex in mesh.Vertices:
            positions.extend((vertex.X, vertex.Y, vertex.Z))
        for face in mesh.Faces:
            a, b, c, d = face
            indices.extend((offset + a, offset + b, offset + c))
            if d != c:
                indices.extend((offset + a, offset + c, offset + d))

    for obj in document.Objects:
        geometry = obj.Geometry
        if isinstance(geometry, rhino.Mesh):
            append_mesh(geometry)
        elif isinstance(geometry, rhino.Brep):
            for face in geometry.Faces:
                append_mesh(face.GetMesh(rhino.MeshType.Any))
        elif isinstance(geometry, rhino.Extrusion):
            append_mesh(geometry.GetMesh(rhino.MeshType.Any))
    if not indices:
        raise ValueError("此 3DM 文件没有保存可用的预览网格，请在 Rhino 中保存渲染网格后重试")
    return dict(positions=positions, indices=indices)


def step_mesh(path):
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.Bnd import Bnd_Box
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("无法读取 STP 文件")
    if not reader.TransferRoots():
        raise ValueError("STP 文件中没有可读取的模型")
    shape = reader.OneShape()
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        raise ValueError("STP 文件中没有可显示的实体")
    diagonal = box.CornerMin().Distance(box.CornerMax())
    BRepMesh_IncrementalMesh(shape, max(diagonal / 1000, 0.001), False, 0.35, True).Perform()
    positions, indices = [], []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, location)
        if mesh is not None:
            offset = len(positions) // 3
            transform = location.Transformation()
            for i in range(1, mesh.NbNodes() + 1):
                point = mesh.Node(i).Transformed(transform)
                positions.extend((point.X(), point.Y(), point.Z()))
            reverse = face.Orientation() == TopAbs_REVERSED
            for i in range(1, mesh.NbTriangles() + 1):
                a, b, c = mesh.Triangle(i).Get()
                if reverse:
                    b, c = c, b
                indices.extend((offset + a - 1, offset + b - 1, offset + c - 1))
        explorer.Next()
    if not indices:
        raise ValueError("STP 文件中没有可显示的三角网格")
    return dict(positions=positions, indices=indices)


def convert(path):
    path = Path(path)
    if path.suffix.lower() == ".3dm":
        return rhino_mesh(path)
    if path.suffix.lower() in {".stp", ".step"}:
        return step_mesh(path)
    raise ValueError("暂不支持此模型格式的三维预览")

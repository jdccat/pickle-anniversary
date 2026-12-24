import bpy, sys, math, os
from mathutils import Vector, Euler
argv=sys.argv[sys.argv.index("--")+1:]
OUT, RES, SAMP = argv[0], int(argv[1]), int(argv[2]); NAMES=argv[3:]
V=Vector
def srgb(h):
    c=[int(h[i:i+2],16)/255 for i in (1,3,5)]
    return tuple(x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in c)+(1,)
CREAM,CORAL,INK,YEL,PINK,BLUE,MINT,LILAC,WHITE,WINE="#fff6ea","#ff6a4d","#2a1a22","#ffc933","#ff9db0","#7cc9ff","#5fd39b","#a594ff","#ffffff","#8e2438"
mats={}
def mat(h,rough=.5,sss=.25,alpha=1,emit=0):
    k=(h,rough,sss,alpha,emit)
    if k in mats: return mats[k]
    m=bpy.data.materials.new(h); m.use_nodes=True; b=m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value=srgb(h); b.inputs["Roughness"].default_value=rough
    b.inputs["Subsurface Weight"].default_value=sss; b.inputs["Subsurface Radius"].default_value=(.3,.16,.1); b.inputs["Subsurface Scale"].default_value=.35
    b.inputs["Alpha"].default_value=alpha
    if emit: b.inputs["Emission Color"].default_value=srgb(h); b.inputs["Emission Strength"].default_value=emit
    mats[k]=m; return m
def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True); mats.clear()
    s=bpy.context.scene; s.render.engine="CYCLES"
    s.cycles.device="CPU"; s.render.threads_mode="FIXED"; s.render.threads=3
    s.cycles.samples=SAMP; s.cycles.use_denoising=True; s.render.film_transparent=True
    s.render.resolution_x=s.render.resolution_y=RES; s.view_settings.view_transform="Standard"
    s.render.image_settings.file_format="PNG"; s.render.image_settings.color_mode="RGBA"
    w=bpy.data.worlds.new("w"); s.world=w; w.use_nodes=True
    w.node_tree.nodes["Background"].inputs[0].default_value=(1,.95,.92,1); w.node_tree.nodes["Background"].inputs[1].default_value=.7
    def area(loc,e,size,col=(1,1,1)):
        l=bpy.data.lights.new("a","AREA"); l.energy=e; l.size=size; l.color=col
        o=bpy.data.objects.new("a",l); o.location=loc; o.rotation_euler=(V((0,0,1))-V(loc)).to_track_quat("-Z","Y").to_euler(); s.collection.objects.link(o)
    area((-3.5,-5,6),235,3.5,(1,.97,.92)); area((4.5,-4,2.5),120,4,(1,.88,.9)); area((2.5,4,5),300,2.5)
def cam(scale,z,tilt=6,x=0):
    c=bpy.data.cameras.new("c"); c.type="ORTHO"; c.ortho_scale=scale
    o=bpy.data.objects.new("c",c); t=math.radians(tilt); o.location=(x,-12*math.cos(t),z+12*math.sin(t)); o.rotation_euler=(math.pi/2-t,0,0)
    bpy.context.scene.collection.objects.link(o); bpy.context.scene.camera=o
def finish(o,m):
    o.data.materials.clear(); o.data.materials.append(m)
    if o.type=="MESH":
        for p in o.data.polygons: p.use_smooth=True
    return o
def ball(loc,scale,m,rot=(0,0,0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48,ring_count=24,location=loc,rotation=rot); o=bpy.context.object
    o.scale=scale if hasattr(scale,"__len__") else (scale,)*3
    return finish(o,m)
def tube(pts,r,m,radii=None):
    c=bpy.data.curves.new("t","CURVE"); c.dimensions="3D"; c.bevel_depth=r; c.bevel_resolution=8; c.use_fill_caps=True; c.resolution_u=12
    s=c.splines.new("NURBS"); s.points.add(len(pts)-1); s.use_endpoint_u=True; s.order_u=min(4,len(pts))
    for i,p in enumerate(pts): s.points[i].co=(*p,1); s.points[i].radius=radii[i] if radii else 1
    o=bpy.data.objects.new("t",c); bpy.context.scene.collection.objects.link(o); o.data.materials.append(m)
    for i in (0,-1): ball(pts[i],r*(radii[i] if radii else 1)*.99,m)
    return o
def box(loc,size,m,bev=.15,rot=(0,0,0)):
    bpy.ops.mesh.primitive_cube_add(size=1,location=loc,rotation=rot); o=bpy.context.object; o.scale=size; bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    b=o.modifiers.new("b","BEVEL"); b.width=bev; b.segments=8; return finish(o,m)
def cyl(loc,r,h,m,bev=.1,rot=(0,0,0),r2=None):
    bpy.ops.mesh.primitive_cone_add(vertices=96,radius1=r,radius2=r if r2 is None else r2,depth=h,location=loc,rotation=rot); o=bpy.context.object
    b=o.modifiers.new("b","BEVEL"); b.width=bev; b.segments=8; b.limit_method="ANGLE"; return finish(o,m)
def blob(parts,m,voxel=.035,smooth=14):
    """부품을 하나의 반죽으로 합친다. parts: ('b',loc,scale,rot)|('t',pts,r)"""
    obs=[]
    for p in parts:
        if p[0]=="m":
            o=ball(p[1],1,m)
            for v in o.data.vertices:
                c=v.co; f=[math.copysign(abs(q)**.8,q) for q in c]; k=1-.1*f[2]
                c.x=f[0]*p[2][0]*k; c.y=f[1]*p[2][1]*k; c.z=f[2]*p[2][2]
            obs.append(o)
        elif p[0]=="b": obs.append(ball(p[1],p[2],m,p[3] if len(p)>3 else (0,0,0)))
        else:
            a,b_,c=[V(q) for q in p[1]]
            for i in range(17):
                t=i/16; q=a*(1-t)**2+b_*2*t*(1-t)+c*t*t; obs.append(ball(q,p[2]*(1+.18*t),m))
    bpy.ops.object.select_all(action="DESELECT")
    for o in obs: o.select_set(True)
    bpy.context.view_layer.objects.active=obs[0]; bpy.ops.object.join(); o=bpy.context.object
    bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
    r=o.modifiers.new("r","REMESH"); r.mode="VOXEL"; r.voxel_size=voxel; r.use_smooth_shade=True
    s=o.modifiers.new("s","SMOOTH"); s.iterations=smooth; s.factor=.6
    bpy.ops.object.modifier_apply(modifier="r"); bpy.ops.object.modifier_apply(modifier="s"); return finish(o,m)

class Kid:
    """종 두 개가 귀인 마시멜로 자명종"""
    def __init__(s,arms,squash=1,bells=0,feet=True):
        s.q=squash; W=1.27/squash**.5; H=1.17*squash
        L,R=arms
        parts=[("m",(0,0,H),(W,1.05,H)),("t",L,.19),("t",R,.19)]
        s.body=blob(parts,mat(CREAM,.6,.35)); s.top=H*2
        c=mat(CORAL,.35,.2)
        if feet:
            for x in (-.55,.55): ball((x,-.42,.08),(.33,.42,.2),c)
        for d in (-1,1):
            g=math.radians(d*(36+bells)); ctr=V((d*.72,0.02,s.top-.16)); n=V((math.sin(g),-.1,math.cos(g))).normalized(); q=n.to_track_quat("Z","Y").to_euler()
            tube([ctr-n*.1,ctr+n*.25],.09,mat(YEL,.3,.1)); s.dome(ctr+n*.2,q,.47,c); ball(ctr+n*.62,.09,mat(YEL,.3,.1))
        if bells is not None:
            tube([(0,.05,s.top-.1),(0,.05,s.top+.22)],.07,mat(YEL,.3,.1)); ball((0,.05,s.top+.3),(.24,.17,.14),mat(YEL,.3,.1))
        dg=bpy.context.evaluated_depsgraph_get(); s.ev=s.body.evaluated_get(dg)
    def dome(s,loc,q,r,m):
        o=ball(loc,(r,r,r*.86),m,q)
        for v in o.data.vertices:
            if v.co.z<0: v.co.z*=.12
        bpy.ops.mesh.primitive_torus_add(major_radius=r*.96,minor_radius=r*.12,major_segments=64,minor_segments=20,location=loc,rotation=q); finish(bpy.context.object,m)
    def hit(s,x,z,off=0):
        ok,l,n,_=s.ev.ray_cast(V((x,-6,z)),V((0,1,0)))
        assert ok,(x,z); return l+n*off,n
    def stick(s,x,z,sc,m,off=0):
        l,n=s.hit(x,z,off); return ball(l,sc,m,n.to_track_quat("Z","Y").to_euler())
    def draw(s,pts,r,m): return tube([s.hit(x,z,.012)[0] for x,z in pts],r,m)
    def cheeks(s,z,x=.86,c=PINK): 
        for d in (-1,1): s.stick(d*x,z,(.17,.12,.03),mat(c,.7,.3))
    def bead(s,x,z,r=.16,look=(0,0),lid=None):
        l,n=s.hit(x,z); ink=mat(INK,.12,0); w=mat(WHITE,.3,0,1,1.0)
        ball(l,(r,.07,r*1.16),ink)
        ball((l.x-r*.32+look[0],l.y-.07,l.z+r*.45+look[1]),(r*.34,.02,r*.34),w); ball((l.x+r*.36+look[0],l.y-.066,l.z-r*.35+look[1]),(r*.16,.02,r*.16),w)
    def smile(s,z,w=.12,d=.07): s.draw([(-w,z),(-w*.6,z-d),(w*.6,z-d),(w,z)],.024,mat(INK,.4,0))
    def shout(s,z,rx,rz):
        l,n=s.hit(0,z); ball(l,(rx,.05,rz),mat(WINE,.5,.1)); ball((l.x,l.y-.03,l.z-rz*.45),(rx*.62,.035,rz*.42),mat("#ff8494",.4,.2))

LD=[(-1.1,-.3,1.0),(-1.42,-.45,.92),(-1.3,-.62,.62)]
flip=lambda a:[(-x,y,z) for x,y,z in a]
UP=[(-1.1,-.1,1.1),(-1.5,-.15,1.2),(-1.58,-.2,1.62)]
CH=[(-1.1,-.4,.95),(-1.45,-.75,1.0),(-1.0,-.92,1.3)]
Z=1.62
def sleep():
    k=Kid(([(-1.1,-.3,.8),(-1.42,-.5,.65),(-1.25,-.65,.35)],[(1.1,-.3,.8),(1.42,-.5,.65),(1.25,-.65,.35)]),.88,bells=8); z=1.4; i=mat(INK,.4,0)
    for d in(-1,1): k.draw([(d*.62-.15,z+.02),(d*.62-.08,z-.07),(d*.62+.08,z-.07),(d*.62+.15,z+.02)],.028,i)
    k.cheeks(z-.17,.88); k.shout(z-.08,.06,.05)
    c=mat(BLUE,.7,.2); t=k.top
    tube([(0,0,t-.22),(.02,0,t+.18),(.12,-.05,t+.62),(.55,-.1,t+.86),(.95,-.15,t+.5)],1,c,[.62,.56,.4,.22,.09])
    bpy.ops.mesh.primitive_torus_add(major_radius=.56,minor_radius=.13,major_segments=64,minor_segments=24,location=(0,0,t-.06)); finish(bpy.context.object,mat(WHITE,.8,.3)); ball((.98,-.16,t+.36),.17,mat(WHITE,.8,.3))
    l,_=k.hit(.12,z-.1); ball((l.x+.17,l.y-.17,l.z-.02),.2,mat("#bfe6ff",.05,0,.55)); ball((l.x+.1,l.y-.36,l.z+.06),(.04,.02,.04),mat(WHITE,.3,0,1,1))
def wake():
    k=Kid((CH,flip(CH)),1,bells=-4); i=mat(INK,.4,0)
    for d in(-1,1):
        k.bead(d*.5,Z+.02,.2); k.draw([(d*.66,Z+.27),(d*.5,Z+.35),(d*.36,Z+.4)],.026,i)
    k.draw([(-.15,Z-.2),(-.09,Z-.13),(-.03,Z-.2),(.03,Z-.13),(.09,Z-.2),(.15,Z-.13)],.022,i)
    b=mat("#59b8ff",.1,.1); ball((1.0,-.62,2.12),(.12,.09,.14),b); tube([(1.0,-.62,2.18),(.99,-.6,2.42)],.075,b,[1,.15])
def ring():
    k=Kid((UP,flip(UP)),1.04,bells=14); i=mat(INK,.4,0); z=Z+.06
    for d in(-1,1): k.draw([(d*.7,z+.13),(d*.56,z+.06),(d*.41,z)],.036,i); k.draw([(d*.41,z),(d*.56,z-.06),(d*.7,z-.13)],.036,i)
    k.cheeks(z-.22,.8); k.shout(z-.18,.19,.17)
    y=mat(YEL,.35,.1)
    for d in(-1,1):
        tube([(d*1.62,-.1,2.55),(d*1.8,-.1,2.62)],.055,y); tube([(d*1.42,-.1,2.92),(d*1.52,-.1,3.1)],.055,y)
def ready():
    S=[(1.1,-.3,1.1),(1.6,-.5,1.35),(.95,-.86,1.95)]
    k=Kid((LD,S),1); i=mat(INK,.4,0); k.bead(-.5,Z); k.bead(.5,Z); k.cheeks(Z-.18); k.smile(Z-.05,.13,.1)
def done():
    k=Kid((UP,flip(UP)),1.05,bells=6); i=mat(INK,.4,0); z=Z+.05
    for d in(-1,1): k.draw([(d*.55-.16,z-.05),(d*.55-.07,z+.1),(d*.55+.07,z+.1),(d*.55+.16,z-.05)],.036,i)
    k.cheeks(z-.2,.84); k.shout(z-.12,.16,.13)
    t=k.top; cyl((0,-.05,t+.36),.4,.95,mat(LILAC,.5,.2),.03,(0,0,0),.02); ball((0,-.05,t+.88),.15,mat(YEL,.6,.2))
    for a,zz,c in((-.18,t+.12,YEL),(.14,t+.2,WHITE),(-.02,t+.42,PINK)): ball((a,-.05-.4*(1-(zz-t+.11)/.95)*math.cos(a*3),zz),(.065,.03,.065),mat(c,.5,.1))
def doubt():
    k=Kid((LD,[(1.1,-.4,.95),(1.35,-1.0,.72),(.52,-1.16,1.16)]),1); i=mat(INK,.4,0)
    for d in(-1,1):
        k.bead(d*.5,Z-.02,.14,(.03,0)); l,_=k.hit(d*.5,Z+.1); ball((l.x,l.y-.03,l.z+.05),(.21,.09,.1),mat(CREAM,.55,.35)); k.draw([(d*.5-.18,Z+.05),(d*.5,Z+.055),(d*.5+.18,Z+.05)],.024,i)
    k.draw([(-.66,Z+.23),(-.5,Z+.25),(-.34,Z+.22)],.026,i); k.draw([(.34,Z+.33),(.5,Z+.42),(.66,Z+.36)],.026,i)
    k.cheeks(Z-.2); k.draw([(-.12,Z-.16),(0,Z-.13),(.1,Z-.17)],.024,i)
def hello():
    k=Kid((LD,flip(UP)),1); k.bead(-.5,Z); k.bead(.5,Z); k.cheeks(Z-.18); k.shout(Z-.12,.12,.1)
def calm():
    c=mat("#fbf3e4",.5,.6); cyl((0,0,1.0),.78,1.75,c,.16); ball((-.45,-.55,1.62),(.15,.15,.34),c); ball((.3,-.68,1.68),(.13,.12,.22),c)
    cyl((0,0,.12),1.25,.2,mat("#9db8b0",.4,.1),.09); tube([(0,0,1.8),(.02,0,2.08)],.035,mat(INK,.6,0))
    ball((0,-.02,2.33),(.2,.17,.27),mat("#ff9a2e",.6,0,1,.45)); tube([(0,-.02,2.4),(.0,-.02,2.6),(.03,-.02,2.86)],.17,mat("#ff9a2e",.6,0,1,.45),[1,.55,.05]); ball((0,-.2,2.25),(.1,.03,.14),mat("#ffe9a8",.5,0,1,.7))
# 작은 물건들
def tilt(a=-12,b=10):
    e=bpy.data.objects.new("e",None); s=bpy.context.scene.collection; s.objects.link(e); e.location=(0,0,1)
    bpy.context.view_layer.update()
    for o in list(s.objects):
        if o.type in("MESH","CURVE") and not o.parent: o.parent=e; o.matrix_parent_inverse=e.matrix_world.inverted()
    e.rotation_euler=Euler((math.radians(b),0,math.radians(a)))
def message():
    m=mat("#4aa8f5",.4,.2); box((0,0,1.15),(2,.7,1.35),m,.33); tube([(-.5,0,.55),(-.62,0,.35),(-.78,0,.12)],.24,m,[1,.6,.12])
    for x in(-.48,0,.48): ball((x,-.36,1.15),(.15,.09,.15),mat(WHITE,.5,.2))
    tilt()
def phone():
    m=mat("#27b573",.35,.2); tube([(-.72,0,1.55),(-.55,0,.75),(.1,0,.2),(.8,0,.3)],.27,m); ball((-.6,-.06,1.6),(.44,.4,.3),m,(0,.35,0)); ball((.82,-.06,.42),(.3,.4,.44),m,(0,.35,0))
    for r in(.42,.78): tube([(.08+r*math.cos(a),0,1.12+r*math.sin(a)) for a in(-.05,.4,.8,1.25,1.62)],.075,mat(YEL,.4,.1))
    tilt(-8,6)
def meal():
    m=mat("#ff7350",.35,.2); 
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32,location=(0,0,1.02)); o=bpy.context.object; o.scale=(1.05,1.05,.88)
    import bmesh; b=bmesh.new(); b.from_mesh(o.data); bmesh.ops.delete(b,geom=[v for v in b.verts if v.co.z>.02],context="VERTS"); b.to_mesh(o.data); finish(o,m); so=o.modifiers.new("s","SOLIDIFY"); so.thickness=.1
    cyl((0,0,.16),.48,.2,m,.06); w=mat("#fffdf6",.8,.4); ball((0,0,1.02),(.95,.95,.5),w)
    for x,y,z in((-.5,-.35,1.3),(.4,-.5,1.28),(.05,-.2,1.5),(-.15,-.65,1.24),(.62,-.05,1.27),(-.35,.1,1.45)): ball((x,y,z),(.21,.2,.15),w)
    tilt(0,14)
def visit():
    for x,c,y in((-.52,"#8f7cf5",0),(.55,"#ffb52e",-.15)):
        blob([("m",(x,y,.7),(.52,.45,.7))],mat(c,.5,.25)); 
        for d in(-1,1): ball((x+d*.16+(.06 if x<0 else -.06),y-.47,.98),(.06,.04,.075),mat(INK,.15,0)); ball((x+d*.3+(.06 if x<0 else -.06),y-.41,.85),(.08,.03,.05),mat(PINK,.7,.2))
    hshape((0,-.3,1.82),.3,mat("#ff5b5b",.3,.2))
def gift():
    box((0,0,.65),(1.6,1.3,1.15),mat("#ff77a8",.45,.2),.14); box((0,0,1.3),(1.78,1.46,.36),mat("#ff77a8",.45,.2),.11); y=mat(YEL,.4,.15)
    box((0,0,.75),(.34,1.36,1.32),y,.05); box((0,0,1.32),(.36,1.52,.4),y,.05)
    for d in(-1,1): tube([(0,-.1,1.55),(d*.5,-.1,2.05),(d*.95,-.1,1.85),(d*.6,-.1,1.5),(0,-.1,1.55)],.12,y)
    ball((0,-.16,1.58),.17,y); tilt(-20,10)
def star():
    pts=[]; parts=[]
    for i in range(5):
        a=math.pi/2+i*math.tau/5; parts.append(("t",((0,0,1.05),(math.cos(a)*.45,0,1.05+math.sin(a)*.45),(math.cos(a)*.8,0,1.05+math.sin(a)*.8)),.24))
    parts.append(("b",(0,0,1.05),(.6,.34,.6))); blob(parts,mat(YEL,.4,.25),.035,20)
    for d in(-1,1): ball((d*.2,-.35,1.12),(.075,.05,.1),mat(INK,.15,0)); ball((d*.38,-.31,.98),(.09,.03,.055),mat("#ff9a6b",.7,.2))
    tube([(-.08,-.37,1.0),(0,-.38,.95),(.08,-.37,1.0)],.022,mat(INK,.4,0)); tilt(-6,2)
def cake():
    cyl((0,0,.12),1.2,.12,mat(WHITE,.4,.1),.05); cyl((0,0,.62),.95,.95,mat("#ffd9a0",.6,.3),.12); w=mat("#ff9fc0",.45,.3); cyl((0,0,1.08),1.0,.34,w,.15)
    for i in range(12):
        a=i*math.tau/12; ball((math.cos(a)*.9,math.sin(a)*.9,.93-(.12 if i%2 else 0)),(.2,.2,.28),w)
    for x,y in((-.42,-.3),(.42,-.3)): ball((x,y,1.36),(.17,.17,.2),mat("#f0364e",.3,.2))
    cyl((0,0,1.55),.1,.65,mat(BLUE,.5,.1),.02); ball((0,0,2.06),(.12,.12,.19),mat("#ff9a2e",.6,0,1,.45)); tilt(0,12)
def hshape(loc,k,m):
    ps=[]
    for d in(-1,1):
        for i in range(22):
            t=i/21; r=(.5*(1-t)+.13*t)*k; ps.append(("b",(loc[0]+d*.42*(1-t)*k,loc[1],loc[2]+(.36-1.08*t)*k),(r,r*.75,r)))
    return blob(ps,m,.035*k,6)
def heart():
    hshape((0,0,1.12),1.05,mat("#ff5b5b",.3,.25)); ball((-.5,-.42,1.5),(.17,.04,.1),mat("#ffd0cb",.3,.1),(0,-.6,0)); tilt(-14,4)
def candle():
    c=mat("#fbf3e4",.5,.5); cyl((0,0,.75),.52,1.2,c,.12); cyl((0,0,.12),.95,.16,mat("#7f9f96",.4,.1),.07); tube([(0,0,1.3),(0,0,1.5)],.035,mat(INK,.6,0))
    ball((0,0,1.68),(.17,.15,.22),mat("#ff9a2e",.6,0,1,.45)); tube([(0,0,1.72),(0,0,1.9),(0,0,2.1)],.14,mat("#ff9a2e",.6,0,1,.45),[1,.5,.05])
BIG={"sleep","wake","ring","ready","done","doubt","hello","calm"}
for n in NAMES:
    reset(); globals()[n]()
    if n in BIG: cam(3.95,1.62)
    else: cam(2.75,1.05)
    bpy.context.scene.render.filepath=os.path.join(OUT,n+".png"); bpy.ops.render.render(write_still=True)

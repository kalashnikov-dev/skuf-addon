import java.awt.image.BufferedImage;
import java.nio.file.*;
import javax.imageio.ImageIO;

class ColliderTextures {
    static final Path ROOT = Path.of("src/main/resources/assets/skufaddon/textures");
    static final String PANEL = "block/multiblock/memetic_collider/overlay_front";

    static void save(BufferedImage image, String name) throws Exception {
        Path path = ROOT.resolve(name + ".png");
        Files.createDirectories(path.getParent());
        ImageIO.write(image, "png", path.toFile());
    }

    static int light(int rgb, int delta) {
        int c = 0xff000000;
        for (int i = 0; i <= 16; i += 8)
            c |= Math.max(0, Math.min(255, ((rgb >> i) & 255) + delta)) << i;
        return c;
    }

    static void panel(boolean lens, int state) throws Exception {
        BufferedImage face = new BufferedImage(32, 32, 2), lights = new BufferedImage(32, 32, 2);
        for (int j=0; j<32; j++) for (int i=0; i<32; i++) {
            double x=i-15.5, y=j-15.5, a=Math.abs(x), b=Math.abs(y);
            double rim=Math.max(Math.max(a,b), (a+b)*.64);
            int bevel = (x+y < 0 ? 1 : -1);
            int c = 0x262536, glow=0;
            if (rim>14.9) c = 0x0b0c19;
            else if (rim>13.7) c = bevel>0 ? 0x8e92aa : 0x36394e;
            else if (rim>11.8) c=0x414559;
            else if (rim>10.9) c=bevel>0 ? 0x141221 : 0x707288;
            else c=0x100f22;
            if (a>=11.5 && b>=11.5 && a<14 && b<14) c = x+y<0 ? 0xa2aac2 : 0x858fa8;
            if (a==12.5 && b==12.5) c=0x171628;
            int accent = state==2 ? 0xffa742 : (x+y*.3<0 ? 0xae54ff : 0x28ece6);
            if ((b==12.5 && a<5 && a!=2.5) || (a==12.5 && b<4 && b!=1.5)) glow=accent;
            if (lens) {
                double d=Math.hypot(x,y);
                if (d<11) c=0x625e82;
                if (d<10) c=0x23233f;
                if (d<9 && d>7 && Math.min(a,b)>1 && Math.abs(a-b)>1) glow=accent;
                if (d<6.9) c=bevel>0 ? 0x717391:0x373654;
                if (d<5.7) c=0x0d0f29;
                if (d<4.6) c=0x512680;
                if (d<3.8) glow=0xb36eff;
                if (d<1.8 || i==14 && j==13) glow=0xf4deff;
                if (Math.min(a,b)<1 && d>6 && d<11) c=0xa9aed3;
            } else {
                if (rim<10.5 && j%3==0) c=0x1e1e35;
                // Two counter-rotating tracks with bright bunches and a collision spark.
                for (int k : new int[]{-1,1}) {
                    double u=.86*x+k*.5*y, v=.86*y-k*.5*x;
                    double d=Math.hypot(u,v*2.15);
                    if (Math.abs(d-9)<1.25) glow=k==1 ? 0xaf60ff : 0x35eddc;
                    if (Math.hypot(u-k*7,v+2)<1.55) glow=0xfaf5ff;
                }
                if (a+b<=3 || Math.min(a,b)<1 && Math.max(a,b)<4) glow=0xfbf0ff;
                if (b==9.5 && a<6 && i%3!=0) c=0x7d769c;
            }
            int shade = ((i*11+j*7+i*j)%9)-4;
            int metal=light(c,shade);
            if (glow!=0) {
                if (state==0) metal=light(((glow>>2)&0x3f3f3f)+0x18152b,shade);
                else lights.setRGB(i,j,light(glow,shade));
            }
            face.setRGB(i,j,metal);
        }
        if (lens) save(state==0?face:lights,"block/ugar_focus_module"+(state==0?"":"_active"));
        else {
            String name=PANEL+new String[]{"","_active","_paused"}[state];
            save(face,name);
            save(lights,name+"_emissive");
        }
    }

    public static void main(String[] args) throws Exception {
        for(int i=0;i<3;i++) panel(false,i);
        panel(true,0);
        panel(true,1);
        BufferedImage halo = new BufferedImage(32,32,2);
        for(int i=0;i<32;i++) for(int j=0;j<32;j++) {
            double r = Math.hypot(i-15.5,j-15.5)/16;
            int opacity=(int)(255*Math.pow(Math.max(0,1-r),2));
            halo.setRGB(i,j,(opacity<<24)|0xffffff);
        }
        save(halo,"effect/collision");
    }
}

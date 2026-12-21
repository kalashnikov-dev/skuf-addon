// Run from the repository root with: java scripts/GameplayGlass.java
// Generates the material and the progress atlas from scratch. No source artwork is required.
import java.awt.*;
import java.awt.geom.*;
import java.awt.image.BufferedImage;
import java.nio.file.*;
import java.util.Random;
import javax.imageio.ImageIO;

class GameplayGlass {
    static final int W = 13 * 32, H = 5 * 32, FRAMES = 48;
    static final int CX = W / 2, CY = H / 2;
    static final Path TEXTURES = Path.of("src/main/resources/assets/skufaddon/textures");
    final Random rng = new Random(23177);
    final Graphics2D g;
    final double time;

    GameplayGlass(Graphics2D graphics, double t) {
        g = graphics;
        time = t;
        // The entire fracture tree uses the same seed at every step. Only the exposed lengths change.
        double[] angles = {3, 17, 34, 52, 79, 111, 130, 147, 161, 174, 191, 201, 222, 243, 264, 289, 307, 326, 340, 352};
        for (double a : angles) {
            double theta = Math.toRadians(a);
            double distance = Math.min((CX + 4) / Math.abs(Math.cos(theta)), (CY + 5) / Math.abs(Math.sin(theta)));
            fissure(CX, CY, theta, distance * 1.07, random(-.025,.08), random(.62,.85), 0);
        }
        // Irregular connecting fractures form triangular shards around the impact site.
        for (int ring = 0; ring < 6; ring++) {
            double r = 5 + ring * ring * 2.8;
            double x = CX + r, y = CY;
            for (int i = 1; i <= 23; i++) {
                double a = i * Math.PI * 2 / 23;
                double nx = CX + Math.cos(a) * r * random(.72, 1.35);
                double ny = CY + Math.sin(a) * r * random(.68, 1.2);
                double start = random(.01,.21) + .11 * ring;
                if (rng.nextDouble() < .95 - ring * .105) {
                    line(x, y, nx, ny, start, start + .08, .68f, 182);
                }
                x = nx;
                y = ny;
            }
        }
        for (int i = 0; i < 140; i++) {
            double a = random(0, 2 * Math.PI), r = 1 + Math.pow(rng.nextDouble(), 2.7) * 55;
            double x = CX + r * Math.cos(a), y = CY + r * Math.sin(a);
            double length = random(1, 6), width = random(1,3);
            int alpha = 60 + rng.nextInt(195);
            if (time > random(0,.35) + .009 * r) {
                shard(x, y, a, length, width, alpha);
            }
        }
        g.setColor(Color.WHITE);
        g.fillRect(CX-2,CY-1,4,2);
        // A few glass splinters catch the light when the final cracks join up.
        for (int i = 0; i < 68; i++) {
            double a = random(0, Math.PI*2), r = random(9,83);
            double width = random(1,7), length = random(5,19);
            int alpha = 32 + rng.nextInt(105);
            if (time > random(.78,.97)) {
                shard(CX + r*Math.cos(a),CY + r*Math.sin(a),a + .3,length,width,alpha);
            }
        }
        // Failing LCD columns appear only in the last part of the recording.
        for (int i = 0; i < 23; i++) {
            int x = CX + (int)(random(-1,1) * random(4,CX-22));
            int y = (int)random(58,103);
            double fail = random(.74,.97);
            int end = rng.nextBoolean() ? 0 : H;
            int color = new int[] {0x769fff,0x93f6ff,0xe68bcb,0xeaf9ff}[rng.nextInt(4)];
            int alpha = 45 + rng.nextInt(83);
            if (time < fail) continue;
            g.setColor(new Color(color | (alpha << 24),true));
            g.drawLine(x, y, x, (int)(y + (end-y)*Math.min(1,(time-fail)*13)));
        }
    }

    double random(double a, double b) { return a + rng.nextDouble() * (b-a); }

    void fissure(double x, double y, double angle, double length, double start, double span, int depth) {
        int n = Math.max(2, (int)(length / (depth == 0 ? 9 : 5)));
        double dir = angle;
        for (int i = 0; i < n; i++) {
            double fraction = (double)i / n;
            double t = start + fraction * span;
            dir = .55 * dir + .45 * angle + random(-.27,.27);
            double step = length / n;
            double nx = x + step * Math.cos(dir), ny = y + step * Math.sin(dir);
            double mx = (nx+x)*.5 + random(-1.3,1.3), my = (ny+y)*.5 + random(-1.3,1.3);
            double half = span / (2*n);
            float width = (float)((depth == 0 ? 1.65 - fraction * .83 : depth == 1 ? .9 : .57) * random(.8,1.2));
            int alpha = depth == 0 ? 255 : depth == 1 ? 204 : 139;
            line(x,y,mx,my,t,t+half,width,alpha);
            line(mx,my,nx,ny,t+half,t+2*half,width,alpha);
            if (depth < 2 && rng.nextDouble() < (depth == 0 ? .43 : .21)) {
                double split = dir + random(.38,1.12) * (rng.nextBoolean() ? -1 : 1);
                fissure(nx, ny, split, random(10,55)/(depth+1), t+2*half, random(.08,.27), depth+1);
            }
            if (depth == 0) {
                double delay = random(.05,.4);
                double size = random(2,12);
                int opacity = rng.nextInt(46) + 10;
                if (time > Math.min(.98, t+delay)) shard(x,y,dir,step,size,opacity);
            }
            x = nx;
            y = ny;
        }
    }

    void shard(double x, double y, double a, double len, double w, int alpha) {
        Path2D p = new Path2D.Double();
        p.moveTo(x,y);
        p.lineTo(x+len*Math.cos(a),y+len*Math.sin(a));
        p.lineTo(x-w*Math.sin(a),y+w*Math.cos(a));
        p.closePath();
        g.setColor(new Color(190,222,255,alpha));
        g.fill(p);
    }

    void line(double x, double y, double tx, double ty, double start, double end, float width, int alpha) {
        if (time <= start) return;
        double f = Math.min(1,(time-start)/(end-start));
        var segment = new Line2D.Double(x,y,x+(tx-x)*f,y+(ty-y)*f);
        if (width > .95) {
            g.setColor(new Color(146,198,255,54));
            g.setStroke(new BasicStroke(width+2));
            g.draw(segment);
        }
        g.setColor(new Color(244,251,255,alpha));
        g.setStroke(new BasicStroke(width, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
        g.draw(segment);
    }

    public static void main(String[] args) throws Exception {
        var glass = new BufferedImage(16, 16, BufferedImage.TYPE_INT_RGB);
        for (int y=0;y<16;y++) for (int x=0;x<16;x++)
            glass.setRGB(x,y, y%2==0 ? 0x0b0e14 : 0x0e1118);
        ImageIO.write(glass, "png", TEXTURES.resolve("block/gameplay_matrix.png").toFile());
        var atlas = new BufferedImage(W*4,H*12, BufferedImage.TYPE_INT_ARGB);
        var preview = new BufferedImage(W*2,H*2,BufferedImage.TYPE_INT_RGB);
        var pg = preview.createGraphics();
        pg.setColor(new Color(0x0b0e14));
        pg.fillRect(0,0,W*2,H*2);
        for(int i=0;i<FRAMES;i++) {
            var frame = atlas.getSubimage(i%4*W,i/4*H,W,H);
            var g = frame.createGraphics();
            g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
            new GameplayGlass(g, (i+1.0)/FRAMES);
            g.dispose();
            if(i%12==11) pg.drawImage(frame,i/12%2*W,i/24*H,null);
        }
        pg.dispose();
        Files.createDirectories(TEXTURES.resolve("effect"));
        ImageIO.write(atlas, "png", TEXTURES.resolve("effect/gameplay_glass.png").toFile());
        Files.createDirectories(Path.of("build"));
        ImageIO.write(preview, "png", Path.of("build/gameplay-glass-preview.png").toFile());
    }
}

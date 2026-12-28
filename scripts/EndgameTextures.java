import java.awt.image.BufferedImage;
import java.nio.file.*;
import javax.imageio.ImageIO;
import static java.lang.Math.*;

/** Run with java scripts/EndgameTextures.java from the project root. Native pixel art, no external inputs. */
class EndgameTextures {
    static BufferedImage img;
    static void canvas(int n){img=new BufferedImage(n,n,BufferedImage.TYPE_INT_ARGB);}
    static void save(String name)throws Exception{
        var path=Path.of("src/main/resources/assets/skufaddon/textures/"+name+".png");
        Files.createDirectories(path.getParent()); ImageIO.write(img,"png",path.toFile());
    }
    static void dot(int x,int y,int c){img.setRGB(x,y,0xff000000|c);}
    static int mix(int a,int b,double t){
        int c=0;
        for(int i=0;i<24;i+=8)c|=((int)(((a>>i)&255)*(1-t)+((b>>i)&255)*t))<<i;
        return c;
    }
    static int steel(int x,int y,int n,int base){
        int d=min(min(x,y),min(n-1-x,n-1-y));
        if(d==0)return 0x141923;
        if(d==1)return x==1||y==1?0x9caab5:0x252835;
        if((x==2||x==n-3)&&(y==2||y==n-3))return 0xc3bfa8;
        return mix(base,0x10121c,((x*13+y*7+x*y)%17)*.011+y*.005);
    }
    static void controls(String id,int k,int color)throws Exception{
        for(int mode=0;mode<3;mode++)for(int em=0;em<2;em++){
            int light=mode==0?mix(color,0x151723,.57):mode==1?color:0xff9f35;
            canvas(32);
            for(int y=0;y<32;y++)for(int x=0;x<32;x++){
                int a=abs(x-16),b=abs(y-15);
                int c=steel(x,y,32,0x586579);
                if(a<13&&b<12)c=b==11||a==12?0x222531:0x0e1621;
                if(a<11&&b<10&&y%3==0)c=0x172535;
                boolean led=(y==28&&x>4&&x<16&&x%3!=0);
                if(y>=27&&y<=28&&x>18&&x<28)c=x%2==0?0x10131e:0x80919c;
                if(k==0){
                    led|=y>=10&&y<=23&&a<=(y-8)/5&&(x==16||y==23)
                        ||(y==11||y==16||y==21)&&a<=(y-4)/2
                        ||y<17&&a>3&&(int)hypot(a,y-10)%4==0;
                }else if(k==1){
                    led|=(b<7&&a+b<=9&&y>10&&(y>13||a>1)&&a<7&&a+b>=6)
                        ||(b==0&&a>=7&&a<11)||(a==0&&b<4)||(a<3&&b==0);
                    if(a==8&&y==8||a==9&&y==9){led=true;light=mode==1?0xacff42:0x609341;}
                    else if(y>=10&&mode==1)light=color;
                }else{
                    led|=a<=8&&(y==7||y==22||a==8&&y>7&&y<=22)
                        ||y<=17&&abs(hypot(a,y-17)-4)<.7||y==17&&a<=6||y==20&&a<=3;
                    if(y==9&&a<=6)c=x%4<2?0xb4833f:0x28272d;
                }
                if(led)c=mode==1&&(x+y)%5==0?mix(light,0xffffff,.55):light;
                if(em==0||led&&mode!=0)dot(x,y,c);
            }
            save("block/multiblock/"+id+"/overlay_front"+new String[]{"","_active","_paused"}[mode]+(em==0?"":"_emissive"));
        }
    }
    static void shells() throws Exception {
        String[] names={"collision_casing","silence_casing","silence_lattice","factory_casing",
                        "heart_conduit","checkpoint_casing","dusk_lantern"};
        int[] metals={0x50446e,0x23505f,0x4792a5,0x5d3946,0x962940,0x525a51,0x886141};
        for(int i=0;i<names.length;i++){
            canvas(16);
            for(int y=0;y<16;y++)for(int x=0;x<16;x++){
                int a=min(x,15-x), b=min(y,15-y), r=a+b, m=min(a,b);
                int c=steel(x,y,16,metals[i]);
                if(m==1)c=mix(metals[i],x==1||y==1?0xd4eaff:0x101421,.43);
                if(m==2 && r==4)c=0xbec5ce;
                switch(i){
                    case 0 -> { // Opposing beam rails in a niobium-coloured jacket
                        if(m>=3 && r<10)c=0x302647;
                        if(m>=3 && r==10)c=x<8?0x9c6adb:0x795baf;
                        if(b==7)c=a<3?0x211935:a<5?0x70edff:0x9176cb;
                        if(a==7 && b<3)c=0x8963af;
                    }
                    case 1 -> {
                        if(m>=3 && r<=9)c=0x142a37;
                        if(a>=4 && a<=6 && b>=3)c=x%2==1?0x0e2830:0x477786;
                        if(a==7)c=b>5?0x99fff4:b==4?0x53cfc8:0x195160;
                        if(a==1 && b>=5)c=0x45abad;
                    }
                    case 2 -> {
                        c=m==0?0x132730:m==1?0x54aeb3:m==2?0x275261:0x173b4c;
                        if(m==1&&r==3)c=0xb6ffff;
                        if(m==2&&r>=8)c=0x67e3e3;
                    }
                    case 3 -> {
                        if(m==3)c=0x211b23;
                        if(m>=4)c=(x+y)%5==0?0x4b3b40:0x40353b;
                        if(b==2&&a>=4)c=(x+y)%4<2?0xac3140:0x261e28;
                        if(a==1&&b>5)c=0xf64b50;
                    }
                    case 4 -> {
                        c=m==0?0x341224:m==1?0xf03b48:m==2?0x811f3c:0x66162b;
                        if(m==1&&r>6)c=0xff9691;
                        if(r<4)c=m==1?0x9b827a:0x302532;
                    }
                    case 5 -> {
                        if(m==1)c=x==1||y==1?0x928670:0x353931;
                        if(m>=3&&r<9)c=0x363f3c;
                        if(m==3&&r>=9)c=0x917243;
                        if(m==2&&r==4)c=0xd7b37a;
                        if(r>=12)c=r==12?0x333632:0x6a705e;
                    }
                    case 6 -> {
                        if(m==1)c=0xa77540;
                        if(m>=2)c=r<7?0x392d2c:r==7?0xcd592b:r==8?0xff9d36:r<11?0xffc553:0xfff2ad;
                        if(a==3||b==3)c=r<8?0x704628:0xe69138;
                        if(a==7&&b<=2||b==7&&a<=2)c=0xffc262;
                    }
                }
                dot(x,y,c);
            }
            save("block/"+names[i]);
        }
    }

    public static void main(String[] args)throws Exception{
        shells();
        controls("singular_vtykatel",0,0x4fe7ff);controls("correct_things_factory",1,0xff3051);controls("pgt_gate",2,0xffce73);
        for(String id:new String[]{"silence_projector","factory_truss","ural_heart_block","gate_section","last_bus_ticket"}){
            canvas(16);
            for(int y=0;y<16;y++)for(int x=0;x<16;x++){
                int a=min(x,15-x),b=min(y,15-y);
                int c=steel(x,y,16,0x576473);
                switch(id){
                    case "last_bus_ticket" -> {
                        if(y<3||y>12||a==0&&b==7)continue;
                        c=b==3?0x885230:x==11&&y%2==1?0x794635:0xefd89b;
                        if(x>1&&x<10&&(y==5||y==10))c=0xb44a35;
                        if(x>2&&x<9&&y>=7&&y<=8&&x%3!=0||x==13&&y%3==1)c=0x384f4f;
                    }
                    case "silence_projector" -> {
                        double r=hypot(7.5-x,7.5-y);
                        if(r<6.4)c=r>5.2?0x172028:r>4.5?0x52bdc1:r>2.6?0x173948:r>1.3?0x478b9c:0xa1fff6;
                        if(a==7||b==7)c=a+b<10?0xe1ffff:c;
                    }
                    case "factory_truss" -> {
                        c=steel(x,y,16,0x694958);
                        if(a==1||b==1)c=0x915564;
                        if(a==0||b==0)c=0x2a2330;
                        if(a==2&&b>4)c=0xd14046;
                        if(b==2&&a==2)c=0xdde1ca;
                    }
                    case "ural_heart_block" -> {
                        if(a+b>5)c=a+b>11?0xd4ff71:a+b==11?0xe72545:a+b>8?0x721931:0x211c29;
                        if(a==b&&a<5)c=0xcb5060;
                    }
                    case "gate_section" -> {
                        c=steel(x,y,16,0x606c5c);
                        if(b==3&&a>=2)c=(x+y)%6<3?0x28231e:0xddaa48;
                        if(b>4&&a>1)c=(x+y)%5==0?0x866148:0x313d39;
                        if(b==7)c=a%4==0?0x171718:0xadaba2;
                        if(b==6&&(x+y)%4==0)c=0xd1c7a6;
                    }
                }
                dot(x,y,c);
            }
            if(id.equals("ural_heart_block")){
                // Eight frames of the inspection window. The outer mounting bolts stay still.
                var base=img;
                img=new BufferedImage(16,128,BufferedImage.TYPE_INT_ARGB);
                for(int f=0;f<8;f++)for(int x=0;x<16;x++)for(int y=0;y<16;y++){
                    int c=base.getRGB(x,y);
                    int r=min(x,15-x)+min(y,15-y);
                    double p=.5-.5*cos(f*PI/4);
                    if(r>11)c=mix(c,0x6a913b,p);
                    else if(r>=8&&r<=11)c=mix(c,0xea1843,.52*(1-p));
                    dot(x,y+16*f,c);
                }
            }
            save((id.startsWith("last")?"item/":"block/")+id);
        }
        canvas(128);
        for(int x=0;x<128;x++)for(int y=0;y<128;y++){
            int c=mix(0x392753,0xff9543,min(1,y/81.));
            if(hypot(x-78,y-71)<14)c=0xffefad;
            else if(y<64&&sin(y*1.7+x*.033)+cos(x*.084) >1.62)c=mix(c,0xffcb76,.36);
            if(y>88+4*sin(.14*x)+2*sin(x*.32))c=0x76604a;
            if(y>97+3*cos(.14*x)-abs(sin(x*1.12))*10)c=0x393e33;
            if(x<40&&y>77+abs(x-25)*.76&&y<111)c=0x2d2925;
            if(x>20&&x<31&&x%5!=0&&y>=91&&y<97)c=0xffb134;
            if(y>109)c=0x383531;
            if(x>=103&&x<=105&&y>53||x>99&&x<109&&y==56||x>=73&&y==(int)(56+.014*(x-104)*(x-104)))c=0x26202e;
            dot(x,y,c);
        }
        save("effect/pgt");
    }
}

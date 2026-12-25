package app.kedian.mobile;

import android.app.*;
import android.os.*;
import android.graphics.*;
import android.graphics.drawable.*;
import android.view.*;
import android.widget.*;
import android.content.*;
import android.content.res.ColorStateList;
import java.util.*;

class Ui extends Activity {
    static final int BG=0xfff3f7f7, WHITE=0xffffffff, INK=0xff122f34, SUB=0xff577074,
        TEAL=0xff006e61, TINT=0xffdef4ec, HAIR=0xffe8efee, WARM=0xffa05b19, RED=0xffac4038;
    static final int M=-1,W=-2;
    int dp(float a){return (int)(a*getResources().getDisplayMetrics().density+0.5f);}
    int size(int a){return a<0?a:dp(a);}
    LinearLayout layout(boolean vertical){
        LinearLayout l=new LinearLayout(this);l.setOrientation(vertical?LinearLayout.VERTICAL:LinearLayout.HORIZONTAL);
        l.setGravity(vertical?Gravity.START:Gravity.CENTER_VERTICAL);return l;
    }
    LinearLayout col(){return layout(true);}
    LinearLayout line(){return layout(false);}
    <T extends View> T put(LinearLayout host,T child,int width,int height,float weight){
        host.addView(child,new LinearLayout.LayoutParams(size(width),size(height),weight));return child;
    }
    <T extends View> T put(LinearLayout host,T child,int width,int height){return put(host,child,width,height,0);}
    <T extends View> T put(LinearLayout host,T child){return put(host,child,M,W);}
    void space(LinearLayout box,int n){if(box.getOrientation()==LinearLayout.VERTICAL)put(box,new Space(this),M,n);else put(box,new Space(this),n,1);}
    void pad(View v,int x,int y){v.setPadding(dp(x),dp(y),dp(x),dp(y));}
    TextView label(String text,float size,int color,boolean bold){
        TextView tv=new TextView(this);tv.setText(text);tv.setTextSize(size);tv.setTextColor(color);
        if(bold)tv.setTypeface(Typeface.create("sans-serif-medium",Typeface.BOLD));
        tv.setGravity(Gravity.CENTER_VERTICAL|Gravity.START);tv.setIncludeFontPadding(false);
        tv.setLineSpacing(dp(2),1);return tv;
    }
    TextView txt(String s,float size,int color){return label(s,size,color,false);}
    TextView single(TextView v){v.setSingleLine(true);v.setEllipsize(android.text.TextUtils.TruncateAt.END);return v;}
    GradientDrawable shape(int color,float radius){
        GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));return d;
    }
    void click(View v,int bg,int radius,Runnable action){
        v.setBackground(new RippleDrawable(ColorStateList.valueOf(0x20006d60),shape(bg,radius),shape(WHITE,radius)));
        v.setOnClickListener(x->action.run());v.setFocusable(true);
    }
    TextView btn(String s,int fg,int bg,Runnable r){
        TextView b=label(s,15,fg,true);b.setGravity(Gravity.CENTER);pad(b,12,8);b.setMinHeight(dp(45));click(b,bg,14,r);return b;
    }
    void toast(String msg){Toast.makeText(this,msg,Toast.LENGTH_SHORT).show();}
    void frame(LinearLayout root){
        root.setBackgroundColor(BG);
        if(Build.VERSION.SDK_INT>=35){
            root.setOnApplyWindowInsetsListener((v,ins)->{
                Insets pad=ins.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout()|WindowInsets.Type.ime());
                v.setPadding(pad.left,pad.top,pad.right,pad.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(root);
    }
    void info(String title,String body){
        new AlertDialog.Builder(this).setTitle(title).setMessage(body).setPositiveButton("知道了",null).show();
    }
    void ask(String title,String body,String ok,Runnable r){
        new AlertDialog.Builder(this).setTitle(title).setMessage(body).setNeutralButton("取消",null).setPositiveButton(ok,(d,i)->r.run()).show();
    }
    View icon(String type,int color){
        return new View(this){
            @Override protected void onDraw(Canvas c){
                float unit=Math.min(getWidth(),getHeight())/24f;
                c.translate(getWidth()/2f-12*unit,getHeight()/2f-12*unit);c.scale(unit,unit);
                Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);p.setColor(color);p.setStrokeWidth(1.85f);
                p.setStrokeCap(Paint.Cap.ROUND);p.setStrokeJoin(Paint.Join.ROUND);p.setStyle(Paint.Style.STROKE);
                switch(type){
                    case "home": c.drawCircle(12,12,9,p);c.drawCircle(12,12,5,p);p.setStyle(Paint.Style.FILL);c.drawCircle(12,12,1.7f,p);c.drawLine(12,12,19,5,p);break;
                    case "log":c.drawArc(3,3,21,21,205,316,false,p);walk(c,p,2.8f,3,3,9,9,9);walk(c,p,12,7,12,12,15.5f,14);break;
                    case "settings":c.drawLine(3,7,7,7,p);c.drawCircle(9.5f,7,2.5f,p);c.drawLine(12,7,21,7,p);c.drawLine(3,17,12,17,p);c.drawCircle(14.5f,17,2.5f,p);c.drawLine(17,17,21,17,p);break;
                    case "user":c.drawCircle(12,7.5f,4,p);c.drawArc(4,14,20,26,180,180,false,p);break;
                    case "number":c.drawLine(9,3,6,21,p);c.drawLine(18,3,15,21,p);c.drawLine(4,9,21,9,p);c.drawLine(3,15,20,15,p);break;
                    case "pin":
                        Path path=new Path();path.moveTo(12,22);path.cubicTo(9,19,4,14.5f,4,10);path.cubicTo(4,0,20,0,20,10);path.cubicTo(20,14.5f,15,19,12,22);c.drawPath(path,p);c.drawCircle(12,10,2.8f,p);break;
                    case "qr":c.drawRect(3,3,9,9,p);c.drawRect(15,3,21,9,p);c.drawRect(3,15,9,21,p);walk(c,p,15,18,15,15,18,15);walk(c,p,21,18,21,21,18,21);break;
                    case "arrow":walk(c,p,10,6,16,12,10,18);break;
                    case "next":walk(c,p,14,6,20,12,14,18);c.drawLine(4,12,19,12,p);break;
                    case "close":c.drawLine(5,5,19,19,p);c.drawLine(5,19,19,5,p);break;
                    case "reload":c.drawArc(3,3,21,21,5,310,false,p);walk(c,p,20,3,20,9,14,9);break;
                    case "clock":c.drawCircle(12,12,9,p);walk(c,p,12,6,12,12,16,14);break;
                    case "bell":walk(c,p,9,20,12,21,15,20);c.drawArc(5,3,19,15,180,180,false,p);walk(c,p,5,9,5,13,3,17,21,17,19,13,19,9);break;
                    case "lock":c.drawRoundRect(4,10,20,21,3,3,p);c.drawArc(7,3,17,16,180,180,false,p);c.drawLine(12,14,12,17,p);break;
                    case "list":c.drawRoundRect(5,3,19,21,2,2,p);c.drawLine(9,8,15,8,p);c.drawLine(9,12,15,12,p);c.drawLine(9,16,12,16,p);break;
                    case "info":c.drawCircle(12,12,9,p);c.drawLine(12,11,12,16,p);c.drawPoint(12,7,p);break;
                    default:p.setStrokeWidth(2.5f);c.drawArc(3,3,21,21,0,270,false,p);walk(c,p,8,11,11.5f,14.5f,20,5);
                }
            }
        };
    }
    static void walk(Canvas c,Paint p,float... xy){
        Path l=new Path();l.moveTo(xy[0],xy[1]);for(int i=2;i<xy.length;i+=2)l.lineTo(xy[i],xy[i+1]);c.drawPath(l,p);
    }
    View tile(String type,int bg,int fg){
        View v=icon(type,fg);FrameLayout f=new FrameLayout(this);f.setBackground(shape(bg,13));f.addView(v,new FrameLayout.LayoutParams(dp(21),dp(21),Gravity.CENTER));return f;
    }
    View artwork(){
        return new View(this){
            @Override protected void onDraw(Canvas c){
                float u=getWidth()/166f;c.scale(u,u);c.translate(97,82);
                Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);p.setStyle(Paint.Style.STROKE);p.setStrokeWidth(0.9f);
                for(int r=21;r<=101;r+=20){
                    p.setColor(r==41?0x528bffe4:0x307ce4d9);c.drawCircle(0,0,r,p);
                }
                p.setColor(0x267ce4d9);
                for(int i=0;i<4;i++){c.drawLine(-72,0,96,0,p);c.rotate(45);}
                c.rotate(-180);
                p.setStyle(Paint.Style.FILL);
                p.setShader(new SweepGradient(0,0,new int[]{0,0,0x72a5ffda,0},new float[]{0,0.61f,0.875f,0.876f}));
                c.drawCircle(0,0,77,p);p.setShader(null);p.setColor(0xff99ffdd);p.setStrokeWidth(1.2f);c.drawLine(0,0,54,-54,p);
                for(float[] a:new float[][]{{-29,-29},{-35,50},{40,10}}){
                    p.setColor(0x3577ffdf);c.drawCircle(a[0],a[1],7,p);p.setColor(0xffa5ffdf);c.drawCircle(a[0],a[1],3,p);
                }
                p.setColor(0x40beffea);c.drawCircle(0,0,15,p);p.setColor(0xffbeffea);c.drawCircle(0,0,9,p);
                p.setStyle(Paint.Style.STROKE);p.setStrokeCap(Paint.Cap.ROUND);p.setStrokeWidth(2.1f);p.setStrokeJoin(Paint.Join.ROUND);
                p.setColor(TEAL);walk(c,p,-4,0,-1,3,4,-3);
            }
        };
    }
}

package app.kedian.mobile;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.graphics.drawable.*;
import android.os.*;
import android.view.*;
import android.widget.*;
import android.text.*;
import android.net.Uri;
import android.provider.Settings;
import java.util.*;
import java.io.*;
import java.text.*;
import java.util.concurrent.*;
import org.json.*;

public final class MainActivity extends Ui {
    private LinearLayout body,nav;
    private ScrollView scroll;
    private Store store;
    private int tab;
    private TextView timer,pushLine;
    private boolean visible;
    private long last;
    private final Handler h=new Handler(Looper.getMainLooper());
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private Runnable grant;
    private final Runnable update=new Runnable(){
        public void run(){
            if(!visible)return;
            if(last!=WatchService.revision)render(false);
            clock();
            h.postDelayed(this,900);
        }
    };
    @Override public void onCreate(Bundle state){
        super.onCreate(state);
        store=Store.get(this);
        if(state!=null)tab=state.getInt("tab",0);
        LinearLayout root=col();scroll=put(root,new ScrollView(this),M,0,1);
        scroll.setVerticalScrollBarEnabled(false);scroll.setFillViewport(true);scroll.setOverScrollMode(View.OVER_SCROLL_IF_CONTENT_SCROLLS);
        body=col();scroll.addView(body,new ScrollView.LayoutParams(M,W));
        View separator=put(root,new View(this),M,1);separator.setBackgroundColor(HAIR);
        nav=put(root,line());nav.setBackgroundColor(WHITE);
        frame(root);
        if(store.readError)toast("原有会话无法读取，请重新登录");
    }
    @Override protected void onSaveInstanceState(Bundle b){super.onSaveInstanceState(b);b.putInt("tab",tab);}
    @Override protected void onResume(){
        super.onResume();visible=true;render(false);h.removeCallbacks(update);h.post(update);
    }
    @Override protected void onPause(){visible=false;h.removeCallbacks(update);super.onPause();}
    @Override protected void onDestroy(){io.shutdownNow();super.onDestroy();}
    @Override protected void onNewIntent(Intent intent){super.onNewIntent(intent);tab=0;render(true);}
    @Override public void onBackPressed(){if(tab!=0){tab=0;render(true);}else super.onBackPressed();}
    String format(long time,String pattern){return new SimpleDateFormat(pattern,Locale.CHINA).format(new Date(time));}
    void clock(){
        WatchService s=WatchService.running;
        if(s!=null && timer!=null){
            long seconds=(s.now()-s.start)/1000;
            timer.setText(String.format(Locale.CHINA,"%02d:%02d:%02d",seconds/3600,seconds/60%60,seconds%60));
            if(pushLine!=null)pushLine.setText("数字推送"+(s.push==null?"准备中":s.push.status)+"   ·   已检查 "+s.polls+" 次");
        }
    }
    void render(boolean reset){
        if(isFinishing()||isDestroyed())return;
        int offset=reset?0:scroll.getScrollY();
        last=WatchService.revision;body.removeAllViews();nav.removeAllViews();timer=null;pushLine=null;
        int width=getResources().getConfiguration().screenWidthDp;
        int inset=Math.max(width<360?15:20,(width-565)/2);
        body.setPadding(dp(inset),dp(16),dp(inset),dp(26));
        if(tab==0)home();else if(tab==1)history();else prefs();
        String[] names={"首页","记录","设置"},icons={"home","log","settings"};
        for(int i=0;i<3;i++){
            final int k=i;int color=tab==i?TEAL:SUB;
            LinearLayout t=put(nav,col(),0,W,1);t.setGravity(Gravity.CENTER);pad(t,4,8);
            View v=put(t,icon(icons[i],color),24,24);space(t,3);
            put(t,label(names[i],12,color,tab==i),W,W);
            click(t,WHITE,10,()->{tab=k;render(true);});
            t.setSelected(i==tab);t.setContentDescription(names[i]);
        }
        clock();scroll.post(()->scroll.scrollTo(0,offset));
    }
    LinearLayout card(){
        LinearLayout box=put(body,col());box.setBackground(shape(WHITE,19));pad(box,3,4);return box;
    }
    void heading(String title,String action,Runnable r){
        space(body,20);LinearLayout head=put(body,line());pad(head,1,0);head.setMinimumHeight(dp(28));
        put(head,label(title,17,INK,true),0,W,1);
        if(action!=null){TextView act=put(head,txt(action,13,TEAL),W,W);pad(act,4,6);click(act,BG,10,r);}
        space(body,9);
    }
    void divider(LinearLayout card){
        View v=put(card,new View(this),M,1);v.setBackgroundColor(0xffeff3f3);
        LinearLayout.LayoutParams lp=(LinearLayout.LayoutParams)v.getLayoutParams();lp.leftMargin=dp(63);lp.rightMargin=dp(12);
    }
    LinearLayout entry(LinearLayout card,String icon,String name,String desc,String value,Runnable r){
        if(card.getChildCount()>0)divider(card);
        LinearLayout row=put(card,line());pad(row,12,14);
        int color=icon.equals("pin")?0xff2263a4:icon.equals("qr")?0xff8a5621:TEAL;
        int bg=icon.equals("pin")?0xffe6f1ff:icon.equals("qr")?0xfffcefdc:TINT;
        put(row,tile(icon,bg,color),38,38);space(row,11);
        LinearLayout text=put(row,col(),0,W,1);put(text,label(name,15,INK,true));
        if(desc!=null){space(text,4);put(text,txt(desc,12,SUB));}
        if(value!=null){
            space(row,5);TextView val=put(row,txt(value,13,TEAL),W,W);val.setMaxWidth(dp(127));
        }
        if(r!=null){
            space(row,2);put(row,icon("arrow",0xff86a09e),16,16);click(row,WHITE,16,r);
        }
        return row;
    }
    void top(String name){
        LinearLayout row=put(body,line());
        if(tab==0){put(row,tile("mark",TEAL,WHITE),36,36);space(row,10);}
        put(row,label(name,tab==0?21:24,INK,true),0,W,1);
        Store.Account a=store.current();
        LinearLayout user=put(row,line(),W,W);pad(user,11,9);put(user,icon("user",TEAL),18,18);space(user,5);
        TextView acct=put(user,single(label(a==null?"账号":a.name,13,INK,true)),W,W);
        acct.setMaxWidth(dp(82));click(user,WHITE,22,this::accounts);
        space(body,18);
    }
    String radarName(){int m=store.num("radar",0);return m==0?"仅提醒":m==1?"手机定位":"已存位置";}
    String waitValue(){Store.Account a=store.current();return a==null?store.str("defaultWait","10%"):a.wait;}
    void home(){
        top("课点签到");
        Store.Account a=store.current();WatchService s=WatchService.running;
        FrameLayout hero=put(body,new FrameLayout(this));
        GradientDrawable gradient=new GradientDrawable(GradientDrawable.Orientation.TL_BR,new int[]{0xff102f37,0xff075151,0xff087865});
        gradient.setCornerRadius(dp(24));hero.setBackground(gradient);hero.setClipToOutline(true);
        int artWidth=Math.min(166,(int)(getResources().getConfiguration().screenWidthDp*0.41));
        FrameLayout.LayoutParams ap=new FrameLayout.LayoutParams(dp(artWidth),dp(artWidth),Gravity.END|Gravity.TOP);
        ap.topMargin=-dp(4);ap.rightMargin=-dp(4);
        hero.addView(artwork(),ap);
        LinearLayout data=col();hero.addView(data,new FrameLayout.LayoutParams(M,W));pad(data,20,20);
        LinearLayout eyebrow=put(data,line());
        View lamp=put(eyebrow,new View(this),7,7);lamp.setBackground(shape(s==null?0xffa7c9c9:0xff88ffb8,10));space(eyebrow,7);
        put(eyebrow,label(s!=null?"监控中":a==null?"厦门大学  /  TronClass":"监控已停止",12,0xffcde4df,true),W,W);
        space(data,16);
        timer=put(data,label(s==null?(a==null?"连接教学平台":"准备就绪"):"00:00:00",s==null?24:28,WHITE,true));
        space(data,7);
        String desc=s==null?(a==null?"登录后可开启课堂签到监控":"每 "+store.num("interval",60)+" 秒检查一次"):s.status;
        TextView sub=put(data,txt(desc,13,0xffc8e4e2));sub.setMaxWidth(dp(222));sub.setMaxLines(2);
        space(data,23);
        LinearLayout buttons=put(data,line());
        LinearLayout main=put(buttons,line(),0,W,1);pad(main,10,13);main.setGravity(Gravity.CENTER);
        put(main,label(s==null?(a==null?"登录厦大账号":"开始监控"):"停止监控",16,0xff073c37,true),W,W);
        if(s==null){space(main,7);put(main,icon("next",0xff073c37),18,18);}
        click(main,0xffbdffdf,15,()->{if(s!=null)stopWatch();else if(a==null)login();else startWatch();});
        if(s!=null){
            space(buttons,10);
            TextView now=put(buttons,btn("立即检查",WHITE,0x28ffffff,()->{s.wake();toast("已请求检查");}),W,W);
            now.setMinHeight(dp(48));space(data,13);pushLine=put(data,txt("",12,0xffd9f4ec));
        }
        if(s==null && a!=null && !WatchService.lastNote.isEmpty()&&!"监控已停止".equals(WatchService.lastNote)){
            space(body,10);
            TextView note=put(body,txt(WatchService.lastNote+" · 查看账号",13,WARM));pad(note,13,12);click(note,0xfffcf0dc,14,this::accounts);
        }
        if(s!=null)for(Engine.Row row:s.rows())task(s,row);
        heading("签到方式",s==null?"监控设置":"查看设置",()->{tab=2;render(true);});
        LinearLayout modes=card();
        entry(modes,"number","数字签到","接收课堂数字码",store.yes("number",true)?"自动提交":"仅提醒",this::numberMode);
        entry(modes,"pin","雷达签到","使用你选择的位置",radarName(),this::radarMode);
        entry(modes,"qr","二维码签到","请在校方应用中扫码","仅提醒",()->info("二维码签到","检测到二维码签到时，课点会提醒你。在校方应用中扫描老师展示的二维码即可。"));
        if(a!=null&&!store.history().isEmpty()){
            heading("最近记录","全部记录",()->{tab=1;render(true);});
            LinearLayout recent=card();int count=0;
            for(JSONObject log:store.history()){logRow(recent,log);if(++count==2)break;}
        }else{
            space(body,14);LinearLayout note=put(body,line());pad(note,4,0);
            put(note,icon("lock",SUB),15,15);space(note,6);
            put(note,txt("非官方客户端 · 登录会话仅在本机加密保存",12,SUB),0,W,1);
        }
    }
    void task(WatchService s,Engine.Row row){
        Rules.Item it=row.item;
        space(body,13);LinearLayout box=card();pad(box,16,16);
        put(box,label(it.type(),12,TEAL,true));space(box,6);put(box,label(it.title,18,INK,true));
        space(box,7);put(box,txt(row.status,14,SUB));
        if(!row.canSend)return;
        space(box,13);LinearLayout buttons=put(box,line());
        if(row.waiting){
            put(buttons,btn("跳过等待",WHITE,TEAL,()->send(s,new Engine.Action(it,true,null,null))),0,W,1);space(buttons,9);
        }
        put(buttons,btn(it.kind==Rules.NUMBER?"输入数字码":"选择位置",TEAL,TINT,()->manual(s,it)),0,W,1);
    }
    void logRow(LinearLayout root,JSONObject row){
        int level=row.optInt("level");String glyph=level==1?"done":level==2?"bell":level==3?"info":"clock";
        entry(root,glyph,row.optString("title"),row.optString("detail"),format(row.optLong("time"),"HH:mm:ss"),null);
    }
    void history(){
        top("监控记录");
        ArrayList<JSONObject> items=store.history();
        if(items.isEmpty()){
            LinearLayout c=card();c.setGravity(Gravity.CENTER);pad(c,18,33);put(c,tile("log",TINT,TEAL),49,49);space(c,15);
            put(c,label("暂无记录",17,INK,true),W,W);space(c,8);
            put(c,txt("开始监控后，这里会显示签到结果",13,SUB),W,W);space(c,21);
            put(c,btn("返回首页",TEAL,TINT,()->{tab=0;render(true);}),W,W);return;
        }
        LinearLayout cap=put(body,line());put(cap,txt("最多保留本账号最近 120 条记录",12,SUB),0,W,1);
        put(cap,btn("清空",RED,WHITE,()->{
            Store.Account a=store.current();
            ask("清空本机记录？","只会清除当前账号的本机记录。","清空",()->{store.set("events"+a.id,new JSONArray());render(true);});
        }),W,W);
        String date="";LinearLayout box=null;
        for(JSONObject log:items){
            String stamp=format(log.optLong("time"),"yyyy 年 M 月 d 日");
            if(!date.equals(stamp)){heading(stamp,null,null);date=stamp;box=card();}
            logRow(box,log);
        }
    }
    void prefs(){
        top("设置");Store.Account a=store.current();
        entry(card(),"user",a==null?"登录厦大账号":a.name,"添加、切换或移除本机账号",null,this::accounts);
        heading("监控",null,null);LinearLayout m=card();
        entry(m,"clock","检查间隔",null,store.num("interval",60)+" 秒",this::interval);
        entry(m,"log","定时停止",null,store.num("timer",0)==0?"手动停止":store.num("timer",0)+" 分钟",this::duration);
        entry(m,"reload","断线重试",null,store.yes("retry",true)?"已开启":"已关闭",this::retry);
        entry(m,"bell","通知权限",null,getSystemService(NotificationManager.class).areNotificationsEnabled()?"已允许":"未开启",this::notificationSettings);
        heading("签到",null,null);LinearLayout modes=card();
        entry(modes,"number","数字签到",null,store.yes("number",true)?"自动提交":"仅提醒",this::numberMode);
        entry(modes,"pin","雷达签到",null,radarName(),this::radarMode);
        entry(modes,"list","已存位置",null,store.places().length()+" 处",this::places);
        entry(modes,"clock","自动提交前",null,Rules.waitLabel(waitValue()),this::waitPref);
        heading("关于",null,null);LinearLayout about=card();
        entry(about,"lock","隐私与使用说明",null,null,this::privacy);
        entry(about,"info","开源许可",null,"1.0.0",this::licenses);
    }

    boolean idle(){
        if(WatchService.running==null)return true;
        toast("请先在首页停止监控");return false;
    }
    void login(){
        if(!idle())return;
        startActivityForResult(new Intent(this,LoginActivity.class),202);
    }
    @Override protected void onActivityResult(int code,int result,Intent data){
        super.onActivityResult(code,result,data);
        if(code==202 && result==RESULT_OK){
            WatchService.lastNote="";
            tab=0;render(true);
        }
    }
    void accounts(){
        if(!idle())return;
        ArrayList<Store.Account> users=store.users();
        if(users.isEmpty()){login();return;}
        String[] labels=new String[users.size()+1];
        for(int i=0;i<users.size();i++){
            Store.Account a=users.get(i);
            labels[i]=a.name+(a.id.equals(store.str("now",""))?"   ·   当前使用":"");
        }
        labels[users.size()]="+  添加账号";
        choose("管理本机账号",labels,index->{
            if(index==users.size()){login();return;}
            Store.Account a=users.get(index);
            choose(a.name,new String[]{"切换到此账号","重新登录","从本机移除"},i->{
                if(i==0){store.set("now",a.id);WatchService.lastNote="";tab=0;render(true);}
                else if(i==1)login();
                else ask("移除 "+a.name+"？","本机保存的登录会话和该账号的监控记录会一并删除。","移除",()->{
                    store.remove(a.id);WatchService.lastNote="";getSystemService(NotificationManager.class).cancelAll();render(true);
                });
            });
        });
    }
    interface Pick{void on(int index);}
    void choose(String title,String[] values,Pick pick){
        new AlertDialog.Builder(this).setTitle(title).setItems(values,(d,i)->pick.on(i)).setNegativeButton("取消",null).show();
    }
    void save(String k,Object value){store.set(k,value);render(false);}
    void numberMode(){
        if(idle())choose("数字签到",new String[]{"收到本课堂推送后自动提交","仅提醒，手动输入数字码"},i->save("number",i==0));
    }
    void radarMode(){
        if(!idle())return;
        choose("雷达签到",new String[]{"仅提醒，签到时选择位置","自动使用手机当前位置","按顺序使用已存位置","管理已存位置"},i->{
            if(i==0)save("radar",0);
            if(i==1)ask("启用当前位置签到？","监控期间，检测到雷达签到并满足等待条件后，应用会获取近期的精确位置并提交给教学平台。","允许定位",()->needLocation(()->save("radar",1)));
            if(i==2){
                if(store.places().length()==0){toast("请先添加位置，再选择此模式");places();}
                else ask("使用已存位置？","仅在检测到雷达签到时按列表顺序提交。请核对位置与实际教室一致。","启用",()->save("radar",2));
            }
            if(i==3)places();
        });
    }
    void interval(){
        if(!idle())return;
        input("检查间隔","两次常规查询的间隔（秒），可填 5 到 3600。",String.valueOf(store.num("interval",60)),true,"保存",s->{
            int val=Integer.parseInt(s);if(val<5||val>3600)throw new IllegalArgumentException();
            save("interval",val);
        });
    }
    void duration(){
        if(idle())choose("定时停止",new String[]{"手动停止","45 分钟","90 分钟","120 分钟","180 分钟","300 分钟"},
            i->save("timer",new int[]{0,45,90,120,180,300}[i]));
    }
    void retry(){
        if(idle())choose("网络中断后",new String[]{"逐步延长间隔，最多重试 10 次","结束监控并提醒我"},i->save("retry",i==0));
    }
    void waitPref(){
        if(!idle())return;
        input("自动提交前","输入人数或比例。例如 5 表示等 5 人，10% 表示等全班的 10%。填 0 立即提交。",waitValue(),false,"保存",s->{
            String value=Rules.waitValue(s);Store.Account a=store.current();
            if(a==null)store.set("defaultWait",value);else store.storeUser(a.id,a.name,a.cookies,value);
            render(false);
        });
    }
    interface Accept{void ok(String s)throws Exception;}
    EditText field(LinearLayout root,String hint,String value,int type){
        EditText v=put(root,new EditText(this));v.setHint(hint);v.setSingleLine(true);
        v.setTextSize(16);v.setTextColor(INK);v.setInputType(type);v.setText(value);v.setSelection(value.length());return v;
    }
    void input(String title,String desc,String value,boolean numeric,String action,Accept accept){
        LinearLayout l=col();pad(l,23,12);put(l,txt(desc,14,SUB));space(l,11);
        EditText v=field(l,"请输入",value,numeric?InputType.TYPE_CLASS_NUMBER:InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        AlertDialog dlg=new AlertDialog.Builder(this).setTitle(title).setView(l).setNegativeButton("取消",null).setPositiveButton(action,null).show();
        dlg.getButton(-1).setOnClickListener(b->{
            try{accept.ok(v.getText().toString().trim());dlg.dismiss();}
            catch(Exception e){v.setError("请检查输入格式和范围");}
        });
    }
    String coords(JSONObject p){return String.format(Locale.US,"%.6f, %.6f",p.optDouble("lat"),p.optDouble("lon"));}
    void places(){
        if(!idle())return;
        JSONArray list=store.places();
        String[] options=new String[list.length()+2];
        for(int i=0;i<list.length();i++){
            JSONObject p=list.optJSONObject(i);options[i]=(i+1)+". "+p.optString("name")+"\n"+coords(p);
        }
        options[list.length()]="+  保存手机当前位置";options[list.length()+1]="+  手动添加经纬度";
        choose("已存位置",options,i->{
            if(i==list.length()){obtain(p->positionInput(p,true,null));return;}
            if(i>list.length()){positionInput(null,true,null);return;}
            JSONObject p=list.optJSONObject(i);
            choose(p.optString("name"),new String[]{"移到首位","删除此位置"},action->{
                if(action==0){
                    list.remove(i);JSONArray ordered=new JSONArray().put(p);
                    for(int j=0;j<list.length();j++)ordered.put(list.optJSONObject(j));
                    save("places",ordered);
                    places();
                }else ask("删除此位置？",p.optString("name")+"  "+coords(p),"删除",()->{
                    list.remove(i);if(list.length()==0&&store.num("radar",0)==2)store.set("radar",0);
                    save("places",list);
                });
            });
        });
    }
    interface PickLocation{void on(JSONObject p);}
    void positionInput(JSONObject p,boolean remember,PickLocation use){
        LinearLayout l=col();pad(l,23,8);
        EditText name=remember?field(l,"备注，如教室名称","",InputType.TYPE_CLASS_TEXT):null;
        int type=InputType.TYPE_CLASS_NUMBER|InputType.TYPE_NUMBER_FLAG_DECIMAL|InputType.TYPE_NUMBER_FLAG_SIGNED;
        EditText lat=field(l,"纬度（-90 至 90）",p==null?"":String.valueOf(p.optDouble("lat")),type);
        EditText lon=field(l,"经度（-180 至 180）",p==null?"":String.valueOf(p.optDouble("lon")),type);
        AlertDialog d=new AlertDialog.Builder(this).setTitle(remember?"添加位置":"输入当前位置").setView(l)
            .setNegativeButton("取消",null).setPositiveButton(remember?"保存":"下一步",null).show();
        d.getButton(-1).setOnClickListener(v->{
            try{
                double a=Double.parseDouble(lat.getText().toString()),b=Double.parseDouble(lon.getText().toString());
                if(!Rules.point(a,b))throw new IllegalArgumentException();
                String label=remember?name.getText().toString().trim():"";
                JSONObject pos=Store.obj("name",label.isEmpty()?"课堂位置":label,"lat",a,"lon",b);
                if(remember)save("places",store.places().put(pos));else use.on(pos);
                d.dismiss();
            }catch(Exception e){lat.setError("请检查经纬度数值");}
        });
    }
    void needLocation(Runnable next){
        if(Locator.permission(this)){next.run();return;}
        grant=next;
        requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION,Manifest.permission.ACCESS_FINE_LOCATION},104);
    }
    void obtain(PickLocation use){
        needLocation(()->{
            final AlertDialog dialog=new AlertDialog.Builder(this).setTitle("正在定位").setMessage("等待手机返回精确位置，最长约 18 秒。").setNegativeButton("取消",null).show();
            Future<?> task=io.submit(()->{
                try{
                    JSONObject pos=Locator.fix(this);
                    runOnUiThread(()->{
                        if(!dialog.isShowing()||isDestroyed()||isFinishing())return;
                        dialog.dismiss();
                        if(pos!=null)use.on(pos);
                        else info("没有获取到位置","请打开系统定位开关，允许精确定位后重试，也可以手动输入当前坐标。");
                    });
                }catch(InterruptedException ignored){}
            });
            dialog.setOnDismissListener(d->task.cancel(true));
        });
    }
    void send(WatchService s,Engine.Action a){
        if(WatchService.running!=s){toast("监控已停止");return;}
        toast(s.act(a)?"正在重新核对签到状态":"已在处理中");
    }
    void manual(WatchService s,Rules.Item it){
        if(it.kind==Rules.NUMBER){
            input("输入数字码",it.title+"\n填写课堂上的 4 位数字，提交时跳过等待。","",true,"提交",v->{
                if(!Rules.code(v))throw new IllegalArgumentException();
                send(s,new Engine.Action(it,false,v,null));
            });return;
        }
        JSONArray ps=store.places();String[] options=new String[2+ps.length()];
        options[0]="获取手机当前位置";options[1]="手动输入经纬度";
        for(int i=0;i<ps.length();i++)options[i+2]=ps.optJSONObject(i).optString("name")+"  "+coords(ps.optJSONObject(i));
        PickLocation picked=p->ask("确认提交位置？",it.title+"\n"+coords(p)+"\n将跳过自动等待。","提交",()->send(s,new Engine.Action(it,false,null,p)));
        choose("选择当前位置",options,i->{if(i==0)obtain(picked);else if(i==1)positionInput(null,false,picked);else picked.on(ps.optJSONObject(i-2));});
    }
    void notificationSettings(){
        try{startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE,getPackageName()));}
        catch(ActivityNotFoundException ex){startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName())));}
    }
    void startWatch(){
        if(store.current()==null){login();return;}
        if(!idle())return;
        String number=store.yes("number",true)?"推送后自动提交":"仅提醒";
        String summary="当前账号　"+store.current().name+"\n数字签到　"+number+"\n雷达签到　"+radarName()+"\n提交条件　"+Rules.waitLabel(waitValue())+
            "\n\n仅在本人到课时使用。启动后会在通知栏显示运行状态，可随时停止。";
        ask("开始本次监控？",summary,"开始",()->{
            if(Build.VERSION.SDK_INT>=33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED)
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},103);
            else prepare();
        });
    }
    void prepare(){
        if(store.num("radar",0)==1&&!Locator.permission(this)){needLocation(this::launch);return;}
        launch();
    }
    void launch(){
        try{
            startForegroundService(new Intent(this,WatchService.class));
            h.postDelayed(()->{if(visible)render(false);},450);
        }catch(RuntimeException e){toast("启动失败，请回到应用前台后重试");}
    }
    void stopWatch(){
        WatchService s=WatchService.running;if(s!=null)s.finishWatch("监控已停止",false);
        render(true);
    }
    @Override public void onRequestPermissionsResult(int code,String[] names,int[] result){
        super.onRequestPermissionsResult(code,names,result);
        if(code==103){
            if(result.length>0&&result[0]==PackageManager.PERMISSION_GRANTED)prepare();
            else ask("暂未开启通知","离开首页后可能看不到课堂提醒。可在设置页开启通知。","继续监控",this::prepare);
        }
        if(code==104){
            Runnable next=grant;grant=null;
            if(Locator.permission(this)&&next!=null)next.run();
            else toast("未获得精确定位权限，请改用手动选择位置");
        }
    }
    void privacy(){
        info("隐私与使用说明","课点签到是个人移植的非官方客户端，请遵守课堂考勤要求。每次只监控一个账号。\n\n通过厦大网页完成认证，应用不读取密码。会话、已存位置、设置及记录由本机 Android 密钥库加密保存。移除账号会删除对应会话和记录，共用的已存位置请在设置中单独删除。\n\n数字签到需提前开始监控，错过推送时可以手动输入。等待策略只统计平台返回的人数，5 秒检查一次，每轮最多 5 分钟。二维码需在校方应用中扫码。\n\n手机定位仅在主动获取位置或已开启自动定位的雷达签到中使用。签到信息直接发往厦大教学平台。请以平台最终记录为准。系统可能因省电或后台时长限制停止监控。");
    }
    void licenses(){
        StringBuilder text=new StringBuilder();
        try{
            for(String f:new String[]{"ABOUT.txt","LICENSE","THIRD_PARTY_LICENSES","APACHE-2.0.txt"}){
                try(BufferedReader r=new BufferedReader(new InputStreamReader(getAssets().open(f),"UTF-8"))){
                    String line;while((line=r.readLine())!=null)text.append(line).append('\n');text.append('\n');
                }
            }
        }catch(IOException e){toast("未能打开许可");}
        info("开源许可",text.toString());
    }
}

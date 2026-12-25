package app.kedian.mobile;

import android.os.*;
import android.view.*;
import android.widget.*;
import android.webkit.*;
import android.net.Uri;
import android.net.http.SslError;
import java.util.concurrent.*;
import java.util.Locale;
import org.json.*;

/** No native password fields, injected scripts or JavaScript bridges. */
public final class LoginActivity extends Ui {
    private WebView web;
    private TextView host,tip,change,retry;
    private FrameLayout slot;
    private ProgressBar progress;
    private Api.Sso sso;
    private Api exchange;
    private int epoch;
    private boolean working,portal;
    private final ExecutorService job=Executors.newSingleThreadExecutor();
    @Override public void onCreate(Bundle saved){
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        if(WatchService.running!=null){finish();return;}
        LinearLayout root=col(),bar=put(root,line());
        pad(bar,10,6);bar.setBackgroundColor(WHITE);
        View x=put(bar,icon("close",INK),38,38);x.setContentDescription("关闭登录");click(x,WHITE,19,this::finish);
        LinearLayout heading=put(bar,col(),0,W,1);
        space(heading,2);put(heading,label("厦门大学统一身份认证",15,INK,true));
        host=put(heading,single(txt("正在准备登录",12,SUB)));space(heading,2);
        retry=put(bar,btn("刷新",TEAL,BG,()->{if(web==null)recreate();else begin(portal);}),W,W);
        retry.setEnabled(false);
        progress=put(root,new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal),M,3);
        slot=put(root,new FrameLayout(this),M,0,1);
        ProgressBar preparing=new ProgressBar(this);
        slot.addView(preparing,new FrameLayout.LayoutParams(dp(36),dp(36),Gravity.CENTER));
        LinearLayout foot=put(root,line());foot.setBackgroundColor(WHITE);pad(foot,12,9);
        tip=put(foot,txt("请在校方页面完成登录",12,SUB),0,W,1);
        change=put(foot,btn("换个入口",TEAL,TINT,()->{if(portal)probe(true);else begin(true);}),W,W);
        change.setEnabled(false);
        frame(root);
        // Render the cancel button and progress UI before loading the system WebView provider.
        root.postDelayed(()->{
            if(isFinishing()||isDestroyed())return;
            job.execute(()->{
                try{
                    CookieManager.getInstance();
                    Api.Sso flow=new Api.Sso();
                    String url=flow.loginUrl();
                    Api.client();
                    runOnUiThread(()->initWeb(flow,url));
                }catch(RuntimeException|LinkageError e){runOnUiThread(this::unavailable);}
            });
        },350);
    }
    private void unavailable(){
        if(isFinishing()||isDestroyed())return;
        host.setText("网页组件不可用");slot.removeAllViews();
        tip.setText("请安装或启用 Android 系统 WebView");
        info("无法打开登录页","请安装或启用 Android 系统 WebView 后重试。");
    }
    private void initWeb(Api.Sso flow,String url){
        if(isFinishing()||isDestroyed())return;
        try{web=new WebView(this);}catch(RuntimeException|LinkageError e){unavailable();return;}
        slot.removeAllViews();slot.addView(web,new FrameLayout.LayoutParams(M,M));
        web.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        WebSettings w=web.getSettings();
        w.setJavaScriptEnabled(true);w.setDomStorageEnabled(true);w.setAllowFileAccess(false);w.setAllowContentAccess(false);
        w.setJavaScriptCanOpenWindowsAutomatically(false);w.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        w.setCacheMode(WebSettings.LOAD_NO_CACHE);w.setBuiltInZoomControls(true);w.setDisplayZoomControls(false);
        w.setUseWideViewPort(true);w.setLoadWithOverviewMode(true);
        android.webkit.CookieManager.getInstance().setAcceptCookie(true);
        android.webkit.CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
        web.setWebChromeClient(new WebChromeClient(){
            public void onProgressChanged(WebView view,int n){progress.setProgress(n);progress.setVisibility(n==100?View.INVISIBLE:View.VISIBLE);}
        });
        web.setWebViewClient(new WebViewClient(){
            @Override public boolean onRenderProcessGone(WebView v,RenderProcessGoneDetail detail){
                // A dead WebView cannot be reused. Retain the native login screen.
                if(v==web){
                    web=null;++epoch;working=false;
                    if(exchange!=null)exchange.close();
                    slot.removeView(v);v.destroy();change.setEnabled(false);
                    if(!isFinishing()&&!isDestroyed()){
                        host.setText("登录页面加载中断");tip.setText("可点刷新重试");
                        LinearLayout box=col();pad(box,24,18);
                        put(box,label("网页组件意外退出",19,INK,true));space(box,12);
                        put(box,txt("点击刷新重新打开校方网页。若问题持续，请更新手机的 Android 系统 WebView 后重试。",15,SUB));
                        slot.addView(box,new FrameLayout.LayoutParams(M,W,Gravity.CENTER));
                        progress.setVisibility(View.INVISIBLE);
                    }
                }
                return true;
            }
            @Override public boolean shouldOverrideUrlLoading(WebView v,WebResourceRequest r){
                if(!r.isForMainFrame())return false;
                return intercept(r.getUrl());
            }
            @Override public void onPageStarted(WebView v,String url,android.graphics.Bitmap icon){
                if("about:blank".equals(url))return;
                Uri u=Uri.parse(url);
                if(intercept(u)){v.stopLoading();return;}
                host.setText(u.getHost());
            }
            @Override public void onPageFinished(WebView v,String url){
                if(portal&&!working&&url.startsWith(Api.BASE+"/"))probe(false);
            }
            @Override public void onReceivedSslError(WebView v,SslErrorHandler h,SslError e){
                h.cancel();tip.setText("学校网站证书校验失败，已停止连接");
            }
            @Override public void onReceivedError(WebView v,WebResourceRequest r,WebResourceError e){
                if(r.isForMainFrame()&&!working)tip.setText("加载失败，请检查网络后刷新");
            }
        });
        retry.setEnabled(true);
        load(false,flow,url);
    }
    private void begin(boolean usePortal){
        if(web==null)return;
        Api.Sso next=new Api.Sso();
        load(usePortal,next,usePortal?Api.BASE+"/":next.loginUrl());
    }
    private void load(boolean usePortal,Api.Sso next,String url){
        if(exchange!=null)exchange.close();
        working=false;portal=usePortal;int request=++epoch;
        change.setEnabled(true);change.setText(usePortal?"验证登录":"换个入口");
        tip.setText(usePortal?"在教学平台登录后点「验证登录」":"请在校方页面完成登录");
        sso=next;web.stopLoading();web.clearHistory();
        WebStorage.getInstance().deleteAllData();
        CookieManager.getInstance().removeAllCookies(x->{
            if(request==epoch&&web!=null)web.loadUrl(url);
        });
    }
    private boolean intercept(Uri u){
        String h=u.getHost();
        if(!"https".equals(u.getScheme())||h==null||!h.toLowerCase(Locale.ROOT).endsWith(".xmu.edu.cn")
                ||u.getUserInfo()!=null || (u.getPort()!=-1&&u.getPort()!=443)){
            tip.setText("已阻止跳转到校外地址");return true;
        }
        if(!portal && "c-mobile.xmu.edu.cn".equals(h) && "/identity-web-login-callback".equals(u.getPath())){
            if(working)return true;
            String code=u.getQueryParameter("code");
            if(!sso.state.equals(u.getQueryParameter("state"))||code==null||code.isEmpty()){
                tip.setText("登录校验未通过，请刷新或换个入口");return true;
            }
            verify(new Api(""),code,true);
            return true;
        }
        return false;
    }
    private void probe(boolean manual){
        if(working)return;
        String cookie=CookieManager.getInstance().getCookie(Api.BASE+"/api/profile");
        if(cookie==null||cookie.isEmpty()){if(manual)tip.setText("请先在网页中登录");return;}
        verify(new Api(cookie),null,manual);
    }
    private void verify(Api client,String code,boolean manual){
        if(working)return;
        working=true;exchange=client;change.setEnabled(false);
        int token=epoch;Api.Sso flow=sso;
        if(manual)tip.setText("正在验证教学平台账号…");
        job.execute(()->{
            try{
                if(code!=null)client.login(flow,code);
                JSONObject p=client.profile();
                String id=Rules.id(p.opt("id")),name=p.optString("name","厦大用户"),cookies=client.cookie();
                runOnUiThread(()->{
                    if(token!=epoch||isFinishing()||isDestroyed())return;
                    if(WatchService.running!=null){finish();return;}
                    Store store=Store.get(this);store.storeUser(id,name,cookies,null);
                    toast(store.writeError?"仅在本次运行保留登录":"已登录 "+name);
                    setResult(RESULT_OK);finish();
                });
            }catch(Exception e){
                runOnUiThread(()->{
                    if(token!=epoch||isFinishing()||isDestroyed())return;
                    working=false;change.setEnabled(true);
                    if(manual)tip.setText(portal?"没有检测到登录，请完成登录后重试":"验证失败，请刷新或换个入口");
                });
            }finally{client.close();}
        });
    }
    @Override public void onBackPressed(){finish();}
    @Override protected void onDestroy(){
        ++epoch;if(exchange!=null)exchange.close();job.shutdownNow();
        if(web!=null){
            web.stopLoading();web.setWebViewClient(new WebViewClient());web.setWebChromeClient(null);
            web.clearCache(true);web.clearHistory();((ViewGroup)web.getParent()).removeView(web);web.destroy();web=null;
        }
        if(sso!=null){
            CookieManager.getInstance().removeAllCookies(null);
            WebStorage.getInstance().deleteAllData();
        }
        super.onDestroy();
    }
}
